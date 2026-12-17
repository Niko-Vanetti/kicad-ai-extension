"""PCB de prueba (.kicad_pcb) armadas desde las netlists de netlist_fixtures.

Cada componente es una huella con pads cuadrados en columna; cada red se rutea
con pistas de pad a pad que salen hacia un carril propio de la red, para no
pisar pads de otras. Se puede quitar una pista, pasar una red por vías a
la capa de abajo o unir la tierra con una zona rellena. Las huellas usan
nombres de bibliotecas que ya trae KiCad; no se crea ninguna.
"""

from __future__ import annotations

from firmware.netlist import parse_components, parse_netlist

FOOTPRINTS = {
    "MCU_Espressif:ESP32-C3": "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.65x3.65mm",
    "Connector:USB_C_Receptacle_USB2.0_16P": "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal",
    "Interface_USB:CH340C": "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm",
    "Memory_Flash:W25Q32JVSS": "Package_SO:SOIC-8_5.23x5.23mm_P1.27mm",
}


def _net(name: str, codes: dict[str, int] | None) -> str:
    return f'(net {codes[name]} "{name}")' if codes is not None else f'(net "{name}")'


def _seg_net(name: str, codes: dict[str, int] | None) -> str:
    return f"(net {codes[name]})" if codes is not None else f'(net "{name}")'


def pcb_from_parts(comps: dict[str, dict], nodes: list[dict], *, drop: tuple[str, ...] = (),
                   via_nets: tuple[str, ...] = (), zone_nets: tuple[str, ...] = (),
                   net_codes: bool = False, unfilled_zone: bool = False) -> str:
    """drop: redes a las que se les quita la primera pista. via_nets: la primera pista
    pasa por dos vías y la capa B.Cu. zone_nets: la red se une con una zona rellena
    en F.Cu en vez de pistas."""
    names = sorted({n["net"] for n in nodes if not n["net"].startswith("unconnected-")})
    codes = {name: i for i, name in enumerate(names, 1)} if net_codes else None
    pos: dict[tuple[str, str], tuple[float, float]] = {}
    out = ['(kicad_pcb (version 20250901) (generator "pcbnew") (generator_version "10.0")',
           '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user))']
    if codes is not None:
        out.append('  (net 0 "")')
        out += [f'  (net {c} "{n}")' for n, c in codes.items()]
    by_ref: dict[str, list[dict]] = {}
    for node in nodes:
        by_ref.setdefault(node["ref"], []).append(node)
    for i, (ref, comp) in enumerate(sorted(comps.items())):
        fx, fy = 20.0 * i, 0.0
        key = f"{comp['lib']}:{comp['part']}"
        fp = FOOTPRINTS.get(key, key)
        out.append(f'  (footprint "{fp}" (layer "F.Cu") (at {fx} {fy})')
        out.append(f'    (property "Reference" "{ref}" (at 0 -2 0) (layer "F.SilkS"))')
        out.append(f'    (property "Value" "{comp["value"]}" (at 0 2 0) (layer "F.Fab"))')
        for k, node in enumerate(by_ref.get(ref, [])):
            px, py = 0.0, 2.0 * k
            pos[(ref, node["pin"])] = (fx + px, fy + py)
            net = node["net"]
            net_s = "" if net.startswith("unconnected-") else " " + _net(net, codes)
            fn = f' (pinfunction "{node["pinfunction"]}")' if node.get("pinfunction") else ""
            pt = f' (pintype "{node["pintype"]}")' if node.get("pintype") else ""
            out.append(f'    (pad "{node["pin"]}" smd rect (at {px} {py}) (size 1 1) '
                       f'(layers "F.Cu" "F.Paste" "F.Mask"){net_s}{fn}{pt})')
        out.append("  )")
    by_net: dict[str, list[tuple[float, float]]] = {}
    for node in nodes:
        by_net.setdefault(node["net"], []).append(pos[(node["ref"], node["pin"])])
    for lane_no, (net, points) in enumerate(by_net.items()):
        if net.startswith("unconnected-"):
            continue
        lane = -6.0 - 0.7 * lane_no
        ns = _seg_net(net, codes)
        if net in zone_nets:
            xs = [p[0] for p in points]
            ys = [p[1] for p in points]
            box = (min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2)
            pts = " ".join(f"(xy {x} {y})" for x, y in
                           ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])))
            fill = "" if unfilled_zone else f'\n    (filled_polygon (layer "F.Cu") (pts {pts}))'
            out.append(f'  (zone {ns} (net_name "{net}") (layer "F.Cu")\n'
                       f'    (polygon (pts {pts})){fill})')
            continue
        for k in range(len(points) - 1):
            if k == 0 and net in drop:
                continue
            a, b = points[k], points[k + 1]
            if k == 0 and net in via_nets:
                v1 = (a[0] + 3, a[1] - 5)
                v2 = (b[0] - 3, b[1] - 5)
                for s, e, lay in ((a, v1, "F.Cu"), (v1, v2, "B.Cu"), (v2, b, "F.Cu")):
                    out.append(f'  (segment (start {s[0]} {s[1]}) (end {e[0]} {e[1]}) (width 0.25) '
                               f'(layer "{lay}") {ns})')
                for v in (v1, v2):
                    out.append(f'  (via (at {v[0]} {v[1]}) (size 0.6) (drill 0.3) '
                               f'(layers "F.Cu" "B.Cu") {ns})')
                continue
            sa, sb = a[0] + 1 + 0.3 * a[1], b[0] + 1 + 0.3 * b[1]
            path = [a, (sa, a[1]), (sa, lane), (sb, lane), (sb, b[1]), b]
            for s, e in zip(path, path[1:]):
                if s != e:
                    out.append(f'  (segment (start {s[0]} {s[1]}) (end {e[0]} {e[1]}) '
                               f'(width 0.25) (layer "F.Cu") {ns})')
    out.append(")")
    return "\n".join(out) + "\n"


def pcb_from_netlist(text: str, **kw) -> str:
    return pcb_from_parts(parse_components(text), parse_netlist(text), **kw)
