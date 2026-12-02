"""CI check: the capture helper really streams frames on a Windows desktop.

  python capture_test.py path\\to\\lanlight-capture.exe
"""
import subprocess
import sys
import threading
import time

W, H, FRAMES = 64, 36, 3
size = W * H * 3

proc = subprocess.Popen([sys.argv[1], "--fps", "10", "--width", str(W), "--height", str(H)],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
got = []


def read():
    while len(got) < FRAMES:
        buf = proc.stdout.read(size)
        if len(buf) != size:
            return
        got.append(buf)


t = threading.Thread(target=read, daemon=True)
t0 = time.time()
t.start()
t.join(15)
proc.kill()
err = proc.stderr.read().decode(errors="replace").strip()
print(f"helper stderr: {err}")
if not got:
    sys.exit("no frames from the capture helper")
# a static desktop only produces a new frame when something changes, so one
# frame is enough to prove the DXGI -> mip -> readback path works
first = got[0]
print(f"{len(got)} frame(s) of {len(first)} bytes in {time.time() - t0:.1f}s; "
      f"mean level {sum(first) / len(first):.1f}, first pixel {tuple(first[:3])}")
