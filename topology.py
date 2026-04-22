from mininet.net import Mininet
from mininet.node import RemoteController
from mininet.topo import Topo
from mininet.log import setLogLevel
from mininet.cli import CLI

class TimeoutTopo(Topo):
    def build(self):
        # Create switch
        s1 = self.addSwitch('s1')

        # Create 3 hosts
        h1 = self.addHost('h1', ip='10.0.0.1/24')
        h2 = self.addHost('h2', ip='10.0.0.2/24')
        h3 = self.addHost('h3', ip='10.0.0.3/24')

        # Connect hosts to switch
        self.addLink(h1, s1)
        self.addLink(h2, s1)
        self.addLink(h3, s1)

def run():
    setLogLevel('info')
    topo = TimeoutTopo()
    # Connect to remote Ryu controller
    net = Mininet(topo=topo,
                  controller=RemoteController('c0', ip='127.0.0.1', port=6633))
    net.start()
    print("=== Topology started. Use CLI to test. ===")
    CLI(net)
    net.stop()

if __name__ == '__main__':
    run()
