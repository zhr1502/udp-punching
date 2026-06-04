#!/usr/bin/env python3
import argparse
import json
import socket
import threading
import time


MAX_DATAGRAM_SIZE = 65535


class PeerState:
    def __init__(self):
        self._lock = threading.Lock()
        self._addr = None
        self._generation = 0

    def snapshot(self):
        with self._lock:
            return self._addr, self._generation

    def update(self, addr):
        with self._lock:
            if self._addr == addr:
                return False
            self._addr = addr
            self._generation += 1
            return True


def parse_args():
    parser = argparse.ArgumentParser(description="Minimal UDP hole punching client")
    parser.add_argument("--id", required=True, help="This client's peer id, for example A")
    parser.add_argument("--target", required=True, help="Target peer id, for example B")
    parser.add_argument("--server-ip", required=True, help="Rendezvous server IP address")
    parser.add_argument("--server-port", type=int, default=9999, help="Rendezvous server UDP port")
    parser.add_argument("--bind-ip", default="0.0.0.0", help="Local IP address to bind")
    parser.add_argument("--bind-port", type=int, default=0, help="Local UDP port to bind; 0 means random")
    parser.add_argument("--register-interval", type=float, default=5.0, help="Seconds between register keepalives")
    return parser.parse_args()


def encode_json(payload):
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def decode_text(data):
    return data.decode("utf-8", errors="replace")


def guess_local_ip():
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_DGRAM)
    except socket.gaierror:
        return None

    for info in infos:
        ip = info[4][0]
        if not ip.startswith("127."):
            return ip
    return None


def local_socket_label(sock):
    ip, port = sock.getsockname()[:2]
    if ip == "0.0.0.0":
        ip = guess_local_ip() or ip
    return ip, port


def send_register(sock, server_addr, peer_id, target_id):
    payload = {
        "type": "register",
        "id": peer_id,
        "target": target_id,
    }
    sock.sendto(encode_json(payload), server_addr)


def peer_addr_from_message(message, target_id):
    if not isinstance(message, dict):
        return None
    if message.get("type") != "peer":
        return None
    if message.get("peer_id") != target_id:
        return None

    peer_ip = message.get("ip")
    peer_port = message.get("port")
    if not peer_ip or peer_port is None:
        return None

    try:
        return peer_ip, int(peer_port)
    except (TypeError, ValueError):
        return None


def print_peer(target_id, peer_addr):
    print(f"PEER {target_id}:", flush=True)
    print(f"{peer_addr[0]}:{peer_addr[1]}", flush=True)


def wait_for_peer(sock, server_addr, peer_id, target_id):
    registered_printed = False
    last_register_at = 0.0

    while True:
        now = time.monotonic()
        if now - last_register_at >= 1.0:
            send_register(sock, server_addr, peer_id, target_id)
            last_register_at = now
            if not registered_printed:
                print("REGISTERED", flush=True)
                registered_printed = True

        try:
            data, addr = sock.recvfrom(MAX_DATAGRAM_SIZE)
        except socket.timeout:
            continue

        text = decode_text(data)
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            print(f"RECV {addr[0]}:{addr[1]} {text}", flush=True)
            continue

        if not isinstance(message, dict) or message.get("type") != "peer":
            print(f"RECV {addr[0]}:{addr[1]} {text}", flush=True)
            continue

        if message.get("peer_id") != target_id:
            print(f"IGNORE peer {message.get('peer_id')}; waiting for {target_id}", flush=True)
            continue

        peer_addr = peer_addr_from_message(message, target_id)
        if peer_addr is None:
            print(f"IGNORE invalid peer message from {addr[0]}:{addr[1]}", flush=True)
            continue

        print_peer(target_id, peer_addr)
        return peer_addr


def listen_loop(sock, peer_state, target_id, success_event, stop_event):
    while not stop_event.is_set():
        try:
            data, addr = sock.recvfrom(MAX_DATAGRAM_SIZE)
        except socket.timeout:
            continue
        except OSError:
            break

        text = decode_text(data)
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            message = None

        if isinstance(message, dict) and message.get("type") == "peer":
            peer_addr = peer_addr_from_message(message, target_id)
            if peer_addr is None:
                print(f"IGNORE invalid peer message from {addr[0]}:{addr[1]}", flush=True)
                continue

            if peer_state.update(peer_addr):
                print_peer(target_id, peer_addr)
                success_event.clear()
            continue

        message_type = message.get("type") if isinstance(message, dict) else None
        if message_type == "punch":
            print("RECV PUNCH", flush=True)

        print(f"RECV {addr[0]}:{addr[1]} {text}", flush=True)

        current_peer_addr, _ = peer_state.snapshot()
        message_from_target = isinstance(message, dict) and message.get("from") == target_id
        if message_from_target and addr != current_peer_addr:
            if peer_state.update(addr):
                print(f"OBSERVED PEER {target_id}:", flush=True)
                print(f"{addr[0]}:{addr[1]}", flush=True)

        current_peer_addr, _ = peer_state.snapshot()
        if (addr == current_peer_addr or message_from_target) and not success_event.is_set():
            print("PUNCH SUCCESS", flush=True)
            success_event.set()


def sender_loop(sock, peer_state, server_addr, peer_id, target_id, register_interval, success_event, stop_event):
    punch_payload = encode_json({
        "type": "punch",
        "from": peer_id,
    })
    heartbeat_payload = encode_json({
        "type": "heartbeat",
        "from": peer_id,
    })
    current_generation = None
    punch_count = 50
    last_register_at = 0.0
    last_heartbeat_at = 0.0

    while not stop_event.is_set():
        now = time.monotonic()
        if now - last_register_at >= register_interval:
            try:
                send_register(sock, server_addr, peer_id, target_id)
            except OSError as exc:
                print(f"REGISTER FAILED: {exc}", flush=True)
                break
            last_register_at = now

        peer_addr, generation = peer_state.snapshot()
        if peer_addr is None:
            stop_event.wait(0.2)
            continue

        if generation != current_generation:
            current_generation = generation
            punch_count = 0

        if success_event.is_set():
            if now - last_heartbeat_at >= 1.0:
                try:
                    sock.sendto(heartbeat_payload, peer_addr)
                except OSError as exc:
                    print(f"SEND HEARTBEAT FAILED: {exc}", flush=True)
                    break
                last_heartbeat_at = now
            stop_event.wait(0.05)
            continue

        if punch_count >= 50:
            stop_event.wait(0.2)
            continue

        try:
            sock.sendto(punch_payload, peer_addr)
            print("SEND PUNCH", flush=True)
        except OSError as exc:
            print(f"SEND PUNCH FAILED: {exc}", flush=True)
            break

        punch_count += 1
        stop_event.wait(0.2)


def main():
    args = parse_args()
    server_addr = (args.server_ip, args.server_port)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((args.bind_ip, args.bind_port))
    sock.settimeout(1.0)

    local_ip, local_port = local_socket_label(sock)
    print(f"LOCAL SOCKET {local_ip}:{local_port}", flush=True)

    stop_event = threading.Event()
    success_event = threading.Event()
    peer_state = PeerState()

    try:
        peer_addr = wait_for_peer(sock, server_addr, args.id, args.target)
        peer_state.update(peer_addr)

        listener = threading.Thread(
            target=listen_loop,
            args=(sock, peer_state, args.target, success_event, stop_event),
            daemon=True,
        )
        sender = threading.Thread(
            target=sender_loop,
            args=(
                sock,
                peer_state,
                server_addr,
                args.id,
                args.target,
                args.register_interval,
                success_event,
                stop_event,
            ),
            daemon=True,
        )
        listener.start()
        sender.start()

        while not stop_event.is_set():
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        sock.close()


if __name__ == "__main__":
    main()
