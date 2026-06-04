#!/usr/bin/env python3
import argparse
import json
import socket


MAX_DATAGRAM_SIZE = 65535


def parse_args():
    parser = argparse.ArgumentParser(description="Minimal UDP hole punching rendezvous server")
    parser.add_argument("--host", default="0.0.0.0", help="IP address to bind")
    parser.add_argument("--port", type=int, default=9999, help="UDP port to bind")
    return parser.parse_args()


def encode_json(payload):
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def public_record(peer_id, addr):
    return {
        "peer_id": peer_id,
        "public_ip": addr[0],
        "public_port": addr[1],
    }


def send_peer(sock, peers, peer_id, target_id):
    peer = peers[peer_id]
    target = peers[target_id]
    payload = {
        "type": "peer",
        "peer_id": target_id,
        "ip": target["addr"][0],
        "port": target["addr"][1],
    }
    sock.sendto(encode_json(payload), peer["addr"])


def try_match(sock, peers, peer_id):
    target_id = peers[peer_id]["target"]
    if target_id not in peers:
        return
    if peers[target_id]["target"] != peer_id:
        return

    left, right = sorted((peer_id, target_id))
    print(f"MATCH {left} <-> {right}", flush=True)
    print(json.dumps(public_record(left, peers[left]["addr"])), flush=True)
    print(json.dumps(public_record(right, peers[right]["addr"])), flush=True)

    send_peer(sock, peers, peer_id, target_id)
    send_peer(sock, peers, target_id, peer_id)


def main():
    args = parse_args()
    peers = {}

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((args.host, args.port))
    print(f"Rendezvous server listening on {args.host}:{args.port}", flush=True)

    try:
        while True:
            data, addr = sock.recvfrom(MAX_DATAGRAM_SIZE)

            try:
                message = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                print(f"IGNORE invalid json from {addr[0]}:{addr[1]}", flush=True)
                continue

            if message.get("type") != "register":
                print(f"IGNORE non-register from {addr[0]}:{addr[1]}", flush=True)
                continue

            peer_id = message.get("id")
            target_id = message.get("target")
            if not peer_id or not target_id:
                print(f"IGNORE register missing id/target from {addr[0]}:{addr[1]}", flush=True)
                continue

            peers[peer_id] = {
                "target": target_id,
                "addr": addr,
            }

            print(f"REGISTER {peer_id} from {addr[0]}:{addr[1]}", flush=True)
            try_match(sock, peers, peer_id)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()


if __name__ == "__main__":
    main()
