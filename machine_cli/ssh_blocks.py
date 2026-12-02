"""Host list sections: parse, render and query `Host`/`Match` blocks of an ssh config."""

# aihealth: disable=primitive_obsession -- ssh config lines, names and ports are plain strings and numbers

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .ssh_keys import key_blob

HEADER = re.compile(r"^\s*(host|match)\s+(.*)$", re.IGNORECASE)
OPTION = re.compile(r"^\s*([A-Za-z]+)\s*[= ]\s*(.*)$")
ROUTE_KEYS = ("lan", "ts", "jump")


@dataclass
class Block:
    """One `Host`/`Match` section with its lines as written."""

    header: str
    lines: List[str] = field(default_factory=list)

    @property
    def names(self) -> List[str]:
        match = HEADER.match(self.header)
        if not match or match.group(1).lower() != "host":
            return []
        return [name.lower() for name in match.group(2).split()]

    @property
    def norm(self) -> Tuple[str, ...]:
        return tuple(
            " ".join(line.split())
            for line in self.lines
            if line.strip() and not line.lstrip().startswith("#")
        )

    def option(self, name: str) -> str:
        for line in self.lines[1:]:
            match = OPTION.match(line)
            if match and match.group(1).lower() == name.lower():
                return match.group(2).strip()
        return ""

    def text(self) -> str:
        return "\n".join(self.lines).rstrip("\n")

    def drop_trailing_blanks(self) -> None:
        while self.lines and not self.lines[-1].strip():
            self.lines.pop()


def parse_blocks(text: str) -> Tuple[List[str], List[Block]]:
    """(lines before the first section, sections); comment lines stay with the
    section they follow, blank lines before a header are dropped from both."""
    preamble: List[str] = []
    blocks: List[Block] = []
    for line in text.splitlines():
        if HEADER.match(line):
            blocks.append(Block(line, [line]))
        elif blocks:
            blocks[-1].lines.append(line)
        else:
            preamble.append(line)
    for block in blocks:
        block.drop_trailing_blanks()
    return preamble, blocks


def defined_names(text: str) -> set:
    return {name for block in parse_blocks(text)[1] for name in block.names}


def without_blocks(text: str, alias: str) -> Tuple[str, List[Block]]:
    """`text` without the sections that define `alias`, and the removed sections."""
    preamble, blocks = parse_blocks(text)
    kept = [b for b in blocks if alias.lower() not in b.names]
    removed = [b for b in blocks if alias.lower() in b.names]
    parts = ["\n".join(preamble).strip("\n")] + [b.text() for b in kept]
    return "\n\n".join(part for part in parts if part).rstrip("\n") + "\n", removed


def network_lines(
    address: str, user: str, port: int, routes: Optional[Dict[str, str]]
) -> List[str]:
    """HostName, User and Port lines; address and port only without routes."""
    lines = []
    direct = not routes
    if address and direct:
        lines.append(f"  HostName {address}")
    if user:
        lines.append(f"  User {user}")
    if port != 22 and direct:
        lines.append(f"  Port {port}")
    return lines


def render_block(
    alias: str,
    *,
    address: str = "",
    user: str = "",
    port: int = 22,
    host_key_alias: str = "",
    routes: Optional[Dict[str, str]] = None,
    names: Sequence[str] = (),
) -> str:
    lines = [f"Host {' '.join([alias, *names])}"]
    lines += network_lines(address, user, port, routes)
    if host_key_alias:
        lines.append(f"  HostKeyAlias {host_key_alias}")
    if routes:
        parts = " ".join(f"{k}={v}" for k, v in routes.items() if v)
        lines.append(f"  ProxyCommand ~/.local/bin/ssh-route %k {parts}")
    return "\n".join(lines)


def route_word(word: str) -> Optional[Tuple[str, str]]:
    """(route, value) of a `lan=..`, `ts=..` or `jump=..` word, else None."""
    key, sep, value = word.partition("=")
    if not (sep and value):
        return None
    return (key, value) if key in ROUTE_KEYS else None


def route_args(block: Block) -> Dict[str, str]:
    """`lan`/`ts`/`jump` of a block whose ProxyCommand is ssh-route, else {}."""
    words = block.option("ProxyCommand").split()
    if not words or not words[0].endswith("ssh-route"):
        return {}
    routes = {}
    for word in words[1:]:
        pair = route_word(word)
        if pair:
            routes[pair[0]] = pair[1]
    return routes


def split_jump(value: str) -> Tuple[str, int]:
    """(`jump host`, port) of a jump route; port 0 when it is missing."""
    host, sep, port = value.rpartition(":")
    if not sep or not port.isdigit():
        return value, 0
    return host, int(port)


def names_of_host(blocks: Sequence[Block], hostname: str) -> set:
    """Host names that point to `hostname`: itself and every alias of a block
    whose HostKeyAlias is `hostname` (as ssh-route recognises the jump host)."""
    wanted = hostname.lower()
    names = {wanted}
    for block in blocks:
        if wanted in block.names or block.option("HostKeyAlias").lower() == wanted:
            names |= set(block.names)
    return names


def host_in_list(text: str, hostname: str) -> bool:
    """True when a block is named `hostname` or has it as HostKeyAlias."""
    wanted = hostname.lower()
    return any(
        wanted in block.names or block.option("HostKeyAlias").lower() == wanted
        for block in parse_blocks(text)[1]
    )


def jump_tunnels(text: str, hostname: str) -> List[Tuple[str, int]]:
    """(alias, port) of every block whose jump route names `hostname`; the alias
    is the block's HostKeyAlias, else its first name, as written (key file names
    keep their case, e.g. machine/ssh_keys/ditschi-ThinkPad-L13-Yoga-Gen-2.pub)."""
    blocks = parse_blocks(text)[1]
    names = names_of_host(blocks, hostname)
    tunnels = []
    for block in blocks:
        jump = route_args(block).get("jump")
        if not jump or not block.names:
            continue
        host, port = split_jump(jump)
        if host.lower() in names and port:
            first = HEADER.match(block.header).group(2).split()[0]
            tunnels.append((block.option("HostKeyAlias") or first, port))
    return sorted(tunnels, key=lambda item: item[1])


def jump_host_names(blocks: Sequence[Block], jump: str) -> set:
    """Every name `jump` goes by: its blocks' names and HostKeyAliases."""
    names = names_of_host(blocks, jump)
    for block in blocks:
        if jump.lower() in block.names:
            names |= {block.option("HostKeyAlias").lower()} - {""}
    return names


def used_tunnel_ports(blocks: Sequence[Block], names: set) -> set:
    """Ports of the jump routes that lead to one of `names`."""
    used = set()
    for block in blocks:
        host, port = split_jump(route_args(block).get("jump", ""))
        if host.lower() in names:
            used.add(port)
    return used


def free_tunnel_port(text: str, jump: str, first: int = 2223) -> int:
    """Lowest port from `first` that no jump route to `jump` uses yet."""
    blocks = parse_blocks(text)[1]
    used = used_tunnel_ports(blocks, jump_host_names(blocks, jump))
    port = first
    while port in used:
        port += 1
    return port


def blobs(text: str) -> List[str]:
    return [key_blob(line) for line in text.splitlines() if line.strip()]
