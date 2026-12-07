"""Constantes e funções usadas pelos scripts de teste do multicast.

Apenas biblioteca padrão.
"""

import json
import os
import socket
import struct

GRUPO_A = "239.1.1.1"
GRUPO_B = "239.1.1.2"
GRUPO_NAO_CADASTRADO = "239.9.9.9"

PORTA_DADOS = 5000   # 1º byte do payload = camada (0, 1 ou 2)
PORTA_NIVEL = 5001   # 1º byte do payload = nível pedido (0, 1 ou 2)
PORTA_ECO = 5002     # eco unicast usado nos testes

TTL = 8              # o padrão do Linux para multicast é 1, que o switch descarta

HOSTS = ("h1", "h2", "h3", "h4")
HOST_IP = {"h%d" % n: "10.0.%d.%d" % (n, n) for n in range(1, 5)}

DIR_OBS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcast_obs")


def nome_host(valor):
    """Aceita 'h2' ou o IP: o CLI do Mininet troca o nome do host pelo IP."""
    valor = valor.strip().lower()
    for host, ip in HOST_IP.items():
        if valor in (host, ip):
            return host
    raise ValueError("host inválido: %s (use h1 a h4)" % valor)


def ip_local():
    """IP da interface por onde sai o multicast neste host."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((GRUPO_A, PORTA_DADOS))
        return s.getsockname()[0]


def preparar_envio(sock, ip, ttl=TTL):
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                    socket.inet_aton(ip))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, ttl)
    # Sem isto o próprio kernel entregaria uma cópia local ao emissor.
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)


def entrar(sock, grupo, ip):
    """Entra no grupo: o kernel envia o IGMPv2 Join."""
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                    socket.inet_aton(grupo) + socket.inet_aton(ip))


def sair(sock, grupo, ip):
    """Sai do grupo: o kernel envia o IGMPv2 Leave."""
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_DROP_MEMBERSHIP,
                    socket.inet_aton(grupo) + socket.inet_aton(ip))


def enviar_dados(sock, grupo, camada, rodada, seq):
    corpo = json.dumps({"rodada": rodada, "seq": seq, "grupo": grupo})
    sock.sendto(bytes([camada]) + corpo.encode(), (grupo, PORTA_DADOS))


def ler_dados(payload):
    """Retorna o dicionário do pacote de dados, ou None."""
    try:
        obj = json.loads(payload[1:].decode())
        obj["camada"] = payload[0]
        return obj
    except (IndexError, UnicodeDecodeError, ValueError, TypeError):
        return None


def enviar_nivel(sock, grupo, nivel):
    sock.sendto(bytes([nivel]), (grupo, PORTA_NIVEL))


def checksum(dados):
    if len(dados) % 2:
        dados += b"\x00"
    total = sum(struct.unpack("!%dH" % (len(dados) // 2), dados))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


def salvar_json(caminho, obj):
    tmp = "%s.%d.tmp" % (caminho, os.getpid())
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, caminho)


def ler_json(caminho):
    try:
        with open(caminho) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
