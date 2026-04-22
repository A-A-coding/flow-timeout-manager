from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, DEAD_DISPATCHER
from ryu.controller.handler import set_ev_cls
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, ipv4
import time
import logging

class FlowTimeoutManager(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super(FlowTimeoutManager, self).__init__(*args, **kwargs)
        self.mac_to_port = {}          # MAC learning table
        self.flow_log = []             # Lifecycle log
        self.logger.setLevel(logging.DEBUG)

    # ──────────────────────────────────────────────
    # 1. Switch Handshake – install table-miss entry
    # ──────────────────────────────────────────────
    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        datapath = ev.msg.datapath
        ofproto  = datapath.ofproto
        parser   = datapath.ofproto_parser

        # Table-miss: send unmatched packets to controller
        match  = parser.OFPMatch()
        actions = [parser.OFPActionOutput(ofproto.OFPP_CONTROLLER,
                                          ofproto.OFPCML_NO_BUFFER)]
        self.add_flow(datapath, priority=0, match=match,
                      actions=actions, idle_timeout=0, hard_timeout=0)
        self.logger.info("[SETUP] Table-miss flow installed on switch %s",
                         datapath.id)

    # ──────────────────────────────────────────────
    # 2. Helper: Install a flow rule with timeouts
    # ──────────────────────────────────────────────
    def add_flow(self, datapath, priority, match, actions,
                 idle_timeout=10, hard_timeout=30, buffer_id=None):
        ofproto = datapath.ofproto
        parser  = datapath.ofproto_parser

        inst = [parser.OFPInstructionActions(
                    ofproto.OFPIT_APPLY_ACTIONS, actions)]

        # OFPFF_SEND_FLOW_REM → controller gets notified when rule expires
        kwargs = dict(
            datapath=datapath,
            priority=priority,
            match=match,
            instructions=inst,
            idle_timeout=idle_timeout,
            hard_timeout=hard_timeout,
            flags=ofproto.OFPFF_SEND_FLOW_REM   # ← KEY for lifecycle tracking
        )
        if buffer_id and buffer_id != ofproto.OFP_NO_BUFFER:
            kwargs['buffer_id'] = buffer_id

        mod = parser.OFPFlowMod(**kwargs)
        datapath.send_msg(mod)

        # Log installation
        entry = {
            'event':   'INSTALLED',
            'match':   str(match),
            'priority': priority,
            'idle_to': idle_timeout,
            'hard_to': hard_timeout,
            'time':    time.strftime('%H:%M:%S')
        }
        self.flow_log.append(entry)
        self.logger.info("[INSTALL] Flow installed | match=%s | idle=%ds hard=%ds",
                         match, idle_timeout, hard_timeout)

    # ──────────────────────────────────────────────
    # 3. Packet-In Handler (MAC learning + forwarding)
    # ──────────────────────────────────────────────
    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in_handler(self, ev):
        msg      = ev.msg
        datapath = msg.datapath
        ofproto  = datapath.ofproto
        parser   = datapath.ofproto_parser
        in_port  = msg.match['in_port']

        pkt     = packet.Packet(msg.data)
        eth_pkt = pkt.get_protocol(ethernet.ethernet)
        if eth_pkt is None:
            return

        dst = eth_pkt.dst
        src = eth_pkt.src
        dpid = datapath.id

        # Learn MAC → port mapping
        self.mac_to_port.setdefault(dpid, {})
        self.mac_to_port[dpid][src] = in_port
        self.logger.debug("[LEARN] Switch %s | %s → port %s", dpid, src, in_port)

        # Decide output port
        if dst in self.mac_to_port[dpid]:
            out_port = self.mac_to_port[dpid][dst]
        else:
            out_port = ofproto.OFPP_FLOOD

        actions = [parser.OFPActionOutput(out_port)]

        # Install flow rule only for known unicast destinations
        if out_port != ofproto.OFPP_FLOOD:
            match = parser.OFPMatch(in_port=in_port, eth_dst=dst, eth_src=src)
            # ── TIMEOUT SETTINGS ──────────────────────────────
            # idle_timeout=10 → removed after 10s of no matching traffic
            # hard_timeout=30 → removed after 30s regardless of traffic
            self.add_flow(datapath, priority=1, match=match,
                          actions=actions,
                          idle_timeout=10,
                          hard_timeout=30,
                          buffer_id=msg.buffer_id)
            if msg.buffer_id != ofproto.OFP_NO_BUFFER:
                return  # buffered packet already forwarded

        # Send packet out (for flood or when no buffer)
        out = parser.OFPPacketOut(
            datapath=datapath,
            buffer_id=msg.buffer_id,
            in_port=in_port,
            actions=actions,
            data=msg.data if msg.buffer_id == ofproto.OFP_NO_BUFFER else None
        )
        datapath.send_msg(out)

    # ──────────────────────────────────────────────
    # 4. Flow-Removed Handler ← CORE of this project
    # ──────────────────────────────────────────────
    @set_ev_cls(ofp_event.EventOFPFlowRemoved, MAIN_DISPATCHER)
    def flow_removed_handler(self, ev):
        msg  = ev.msg
        reason_map = {
            ev.msg.datapath.ofproto.OFPRR_IDLE_TIMEOUT:  'IDLE_TIMEOUT',
            ev.msg.datapath.ofproto.OFPRR_HARD_TIMEOUT:  'HARD_TIMEOUT',
            ev.msg.datapath.ofproto.OFPRR_DELETE:         'DELETED',
            ev.msg.datapath.ofproto.OFPRR_GROUP_DELETE:   'GROUP_DELETE',
        }
        reason = reason_map.get(msg.reason, 'UNKNOWN')

        entry = {
            'event':        'REMOVED',
            'reason':        reason,
            'match':         str(msg.match),
            'duration_sec':  msg.duration_sec,
            'packet_count':  msg.packet_count,
            'byte_count':    msg.byte_count,
            'time':          time.strftime('%H:%M:%S')
        }
        self.flow_log.append(entry)

        self.logger.info(
            "[REMOVED] Reason=%s | match=%s | duration=%ds | packets=%d",
            reason, msg.match, msg.duration_sec, msg.packet_count
        )
        self._print_lifecycle_summary()

    # ──────────────────────────────────────────────
    # 5. Print lifecycle summary to console
    # ──────────────────────────────────────────────
    def _print_lifecycle_summary(self):
        installed = sum(1 for e in self.flow_log if e['event'] == 'INSTALLED')
        removed   = sum(1 for e in self.flow_log if e['event'] == 'REMOVED')
        self.logger.info(
            "[LIFECYCLE] Total Installed=%d | Total Removed=%d | Active≈%d",
            installed, removed, installed - removed
        )
