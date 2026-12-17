"""
This machine's own addresses, as another device on the network sees them.

Its own module because two things need it for two reasons: `focusctl pair`
prints them so a phone that cannot find this machine can be told where it
is, and the API needs them to answer whether a caller is on this network,
which on IPv6 is a question only this machine can answer.
"""

from __future__ import annotations


def lan_addresses() -> tuple[str, ...]:
    """
    This machine's addresses as another device on the network would reach it.

    Found by opening a UDP socket towards an address and asking the kernel
    which local address it would use. Nothing is sent and nothing connects;
    it is just the routing table answering a question. Simpler and more
    honest than parsing `ip addr`, which lists addresses that cannot
    necessarily be reached from anywhere useful.
    """
    import socket

    found = []
    for family, probe in ((socket.AF_INET, ("192.168.1.1", 1)), (socket.AF_INET6, ("2001:4860:4860::8888", 1))):
        sock = socket.socket(family, socket.SOCK_DGRAM)
        try:
            sock.connect(probe)
            address = sock.getsockname()[0]
            if address and address not in found:
                found.append(address)
        except OSError:
            pass
        finally:
            sock.close()
    return tuple(found)
