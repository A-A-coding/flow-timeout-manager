"""
Regression Test: Verify timeout behavior is consistent across runs.
Run this after each code change to ensure nothing broke.
"""
import subprocess
import time
import re

TIMEOUT_IDLE = 10  # Must match controller setting
TOLERANCE    = 3   # Acceptable deviation in seconds

def get_flow_count():
    result = subprocess.run(
        ['sudo', 'ovs-ofctl', 'dump-flows', 's1'],
        capture_output=True, text=True
    )
    lines = [l for l in result.stdout.split('\n') if 'priority=1' in l]
    return len(lines)

def test_idle_timeout_removal():
    print("\n[TEST] Idle Timeout Removal")
    # Trigger a flow (assume h1 and h2 are reachable)
    subprocess.run(['sudo', 'mn', '--test', 'pingall'], capture_output=True)
    time.sleep(1)

    flows_before = get_flow_count()
    print(f"  Flows after ping: {flows_before}")
    assert flows_before > 0, "FAIL: No flows installed after ping"

    print(f"  Waiting {TIMEOUT_IDLE + TOLERANCE}s for idle timeout...")
    time.sleep(TIMEOUT_IDLE + TOLERANCE)

    flows_after = get_flow_count()
    print(f"  Flows after timeout: {flows_after}")
    assert flows_after == 0, f"FAIL: Expected 0 flows, got {flows_after}"
    print("  PASS: Flows correctly removed on idle timeout")

if __name__ == '__main__':
    test_idle_timeout_removal()
    print("\n=== All regression tests passed ===")
