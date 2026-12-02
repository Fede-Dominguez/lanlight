"""Govee LAN driver.

Govee devices listen for JSON-over-UDP commands on port 4003 and reply to
devStatus requests on the fixed port 4002 (not the sender's ephemeral port),
so reading status requires binding 4002. Discovery is a multicast scan on 4001.
The ambilight uses Govee's razer/DreamView protocol (binary frames over the
same control port).
"""
import json
import socket

from .base import LightDriver

# Govee-specific fixed UDP ports (same for every device, not configurable).
CONTROL_PORT = 4003       # commands are sent here
RESPONSE_PORT = 4002      # device replies (devStatus) arrive here
MULTICAST_ADDR = "239.255.255.250"
MULTICAST_PORT = 4001


def _parse(data: bytes):
    """Best-effort parse of a Govee reply; returns the inner data dict or None."""
    try:
        return json.loads(data)["msg"]["data"]
    except (ValueError, KeyError, TypeError):
        return None


def _local_ipv4s():
    """This machine's non-loopback IPv4 addresses (best effort)."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    return sorted({i[4][0] for i in infos if not i[4][0].startswith("127.")})


class GoveeDriver(LightDriver):
    name = "govee"
    label = "Govee"
    supports_ambilight = True

    def __init__(self):
        # Dedicated socket reused for the high-rate ambilight stream.
        self._ambi_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    # ---- low level -------------------------------------------------------

    def _send(self, ip, cmd, data):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(json.dumps({"msg": {"cmd": cmd, "data": data}}).encode(),
                 (ip, CONTROL_PORT))
        s.close()

    # ---- discovery -------------------------------------------------------

    @classmethod
    def discover(cls, timeout=3):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", RESPONSE_PORT))
        s.settimeout(timeout)
        msg = json.dumps({"msg": {"cmd": "scan", "data": {"account_topic": "reserve"}}})
        s.sendto(msg.encode(), (MULTICAST_ADDR, MULTICAST_PORT))
        # The default route may not be the LAN the light is on (common on
        # Windows with VPN / Hyper-V / WSL adapters): ask on every interface.
        for local in _local_ipv4s():
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                             socket.inet_aton(local))
                s.sendto(msg.encode(), (MULTICAST_ADDR, MULTICAST_PORT))
            except OSError:
                pass
        found = []
        try:
            while True:
                data, _ = s.recvfrom(4096)
                info = _parse(data)
                if not info or "ip" not in info:
                    continue
                dev = {"ip": info["ip"], "sku": info.get("sku"),
                       "id": info.get("device")}
                if dev not in found:
                    found.append(dev)
        except socket.timeout:
            pass
        finally:
            s.close()
        return found

    # ---- control ---------------------------------------------------------

    def turn(self, ip, on):
        self._send(ip, "turn", {"value": 1 if on else 0})

    def set_brightness(self, ip, value):
        self._send(ip, "brightness", {"value": max(1, min(100, int(value)))})

    def set_color(self, ip, r, g, b):
        self._send(ip, "colorwc",
                   {"color": {"r": int(r), "g": int(g), "b": int(b)},
                    "colorTemInKelvin": 0})

    def set_temperature(self, ip, kelvin):
        self._send(ip, "colorwc",
                   {"color": {"r": 0, "g": 0, "b": 0},
                    "colorTemInKelvin": max(2000, min(9000, int(kelvin)))})

    def status(self, ip, timeout=2):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", RESPONSE_PORT))
        s.sendto(json.dumps({"msg": {"cmd": "devStatus", "data": {}}}).encode(),
                 (ip, CONTROL_PORT))
        s.settimeout(timeout)
        try:
            data, _ = s.recvfrom(4096)
        except socket.timeout:
            return None
        finally:
            s.close()
        raw = _parse(data)
        if raw is None:
            return None
        c = raw.get("color") or {}
        color = (c.get("r", 0), c.get("g", 0), c.get("b", 0)) if c else None
        return {
            "on": bool(raw.get("onOff")),
            "brightness": raw.get("brightness"),
            "color": color,
            "temperature": raw.get("colorTemInKelvin") or None,
        }

    # ---- ambilight (razer / DreamView protocol) --------------------------

    def _send_pt(self, ip, data_bytes):
        import base64
        pt = base64.b64encode(bytes(data_bytes)).decode()
        pkt = {"msg": {"cmd": "razer", "data": {"pt": pt}}}
        self._ambi_sock.sendto(json.dumps(pkt).encode(), (ip, CONTROL_PORT))

    def _razer_mode(self, ip, enable):
        self._send_pt(ip, [0xBB, 0x00, 0x01, 0xB1, int(enable),
                           0x0A if enable else 0x0B])

    def ambilight_begin(self, ip):
        import time
        # UDP isn't reliable: repeat the power-on and razer activation.
        for _ in range(3):
            self._ambi_sock.sendto(
                json.dumps({"msg": {"cmd": "turn", "data": {"value": 1}}}).encode(),
                (ip, CONTROL_PORT))
            self._razer_mode(ip, True)
            time.sleep(0.15)

    def ambilight_send(self, ip, colors):
        """colors: list of (r, g, b). DreamView protocol, gradient byte 0 (H6609)."""
        body = [0, len(colors)]
        for r, g, b in colors:
            body += [int(r), int(g), int(b)]
        pkt = [0xBB, (len(body) >> 8) & 0xFF, len(body) & 0xFF, 0xB0] + body
        checksum = 0
        for x in pkt:
            checksum ^= x
        pkt.append(checksum)
        self._send_pt(ip, pkt)

    def ambilight_end(self, ip):
        self._razer_mode(ip, False)
