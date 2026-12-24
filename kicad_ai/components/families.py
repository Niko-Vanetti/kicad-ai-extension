"""Familias de componentes: un modelo general por familia.

Cada familia define:
- qué valores hay que leer del datasheet (con unidades y dónde suelen estar),
- cómo se calculan los parámetros SPICE a partir de esos valores (fit),
- cómo se escribe el modelo para ngspice (render),
- qué comprobaciones se simulan para validar el modelo (checks),
- cómo se vincula con un símbolo que ya existe en KiCad (campos Sim.*).

Dos piezas equivalentes (por ejemplo dos MOSFET que solo difieren en
Rds(on)) usan la misma familia: solo cambian los valores del datasheet y el
ajuste recalcula los parámetros afectados.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

VT = 0.025852  # tensión térmica a 27 °C (temperatura nominal de ngspice)


def fmt(x: float) -> str:
    """Número en formato SPICE compacto y sin pérdida útil."""
    if x == 0:
        return "0"
    return f"{x:.6g}"


@dataclass
class Field:
    name: str
    unit: str
    description: str
    required: bool = False
    kind: str = "number"  # number | points | text


@dataclass
class Check:
    """Comprobación simulada: compara lo que dice el datasheet con ngspice."""
    name: str
    description: str
    target: float
    tolerance: float          # error relativo permitido (0.1 = 10 %)
    netlist: str              # imprime "KAI value <x>"
    transform: Callable[[float], float] = lambda v: v


@dataclass
class Family:
    id: str
    title: str
    kind: str                  # "model" (.model en Sim.Params) o "subckt"
    spice_type: str            # VDMOS, D, NPN, PNP, o nombre de subcircuito
    sim_device: str            # valor de Sim.Device en KiCad 10
    sim_type: str              # valor de Sim.Type ("" si no aplica)
    pins: list[str]            # pines del modelo tal como los nombra Sim.Pins de KiCad
    fields: list[Field]
    key_specs: list[str]       # valores que identifican equivalentes
    fit: Callable[[dict], tuple[dict, list[str]]]
    checks: Callable[[str, dict, dict], list[Check]]
    render_subckt: Callable[[str, dict], str] | None = None
    notes: list[str] = field(default_factory=list)

    def schema(self) -> dict:
        """Lo que la IA debe extraer del datasheet para esta familia."""
        return {
            "family": self.id,
            "title": self.title,
            "fields": [
                {"name": f.name, "unit": f.unit, "description": f.description,
                 "required": f.required, "kind": f.kind}
                for f in self.fields
            ],
            "rules": [
                "Copia cada valor tal como aparece en el datasheet, en unidades SI "
                "(ohm, V, A, F, s, S). Usa el valor típico; si solo hay mínimo y máximo, "
                "da los dos con los sufijos _min y _max.",
                "Para cada valor indica la página y la tabla o figura de donde sale "
                "(campo sources: {nombre: 'p. 3, tabla Electrical Characteristics'}).",
                "No inventes valores: si no aparece, déjalo fuera. El ajuste usa valores "
                "típicos de la familia y lo marca como estimado.",
                "Los valores leídos de curvas van como listas de puntos [x, y].",
            ] + self.notes,
        }

    def model_line(self, model_name: str, params: dict) -> str:
        if self.kind != "model":
            raise ValueError("Esta familia es un subcircuito")
        body = " ".join(f"{k}={fmt(v)}" if not isinstance(v, bool) else k
                        for k, v in params.items() if v is not False)
        return f".model {model_name} {self.spice_type}({body})"

    def spice_text(self, model_name: str, params: dict) -> str:
        if self.kind == "model":
            return self.model_line(model_name, params)
        assert self.render_subckt is not None
        return self.render_subckt(model_name, params)


def _need(values: dict, *names: str) -> None:
    missing = [n for n in names if values.get(n) in (None, "")]
    if missing:
        raise ValueError("Faltan valores del datasheet: " + ", ".join(missing))


def _typ(values: dict, name: str) -> float | None:
    """Valor típico, o el centro entre mínimo y máximo."""
    if values.get(name) is not None:
        return float(values[name])
    lo, hi = values.get(name + "_min"), values.get(name + "_max")
    if lo is not None and hi is not None:
        return (float(lo) + float(hi)) / 2
    return None


# ---------------------------------------------------------------- diodo ----

def fit_diode_points(points: list[list[float]], n_default: float = 1.0
                     ) -> tuple[float, float, float]:
    """Ajusta Is, N y Rs a puntos (If, Vf) con mínimos cuadrados lineales.

    Vf = N·Vt·ln(If/Is) + Rs·If  es lineal en  a = N·Vt,  b = -N·Vt·ln(Is),  Rs.
    Con 1 punto: N fijo y Rs = 0. Con 2: N libre, Rs = 0. Con 3 o más: todo libre.
    """
    pts = sorted((float(i), float(v)) for i, v in points if float(i) > 0)
    if not pts:
        raise ValueError("Hace falta al menos un punto (If, Vf)")
    if len(pts) == 1:
        i, v = pts[0]
        return i / math.exp(v / (n_default * VT)), n_default, 0.0
    if len(pts) == 2:
        (i1, v1), (i2, v2) = pts
        a = (v2 - v1) / math.log(i2 / i1)
        n = max(a / VT, 0.5)
        return i1 / math.exp(v1 / (n * VT)), n, 0.0
    # 3+ puntos: resolver [ln I, 1, I] · [a, b, rs] = V
    rows = [(math.log(i), 1.0, i, v) for i, v in pts]
    ata = [[sum(r[p] * r[q] for r in rows) for q in range(3)] for p in range(3)]
    atb = [sum(r[p] * r[3] for r in rows) for p in range(3)]
    a, b, rs = _solve3(ata, atb)
    if rs < 0:  # sin resistencia serie apreciable: repetir con dos parámetros
        is_, n, _ = fit_diode_points([[pts[0][0], pts[0][1]], [pts[-1][0], pts[-1][1]]])
        return is_, n, 0.0
    n = max(a / VT, 0.5)
    return math.exp(-b / a), n, rs


def _solve3(m: list[list[float]], y: list[float]) -> list[float]:
    """Eliminación gaussiana con pivoteo para un sistema 3x3."""
    a = [row[:] + [y[i]] for i, row in enumerate(m)]
    for c in range(3):
        p = max(range(c, 3), key=lambda r: abs(a[r][c]))
        a[c], a[p] = a[p], a[c]
        if abs(a[c][c]) < 1e-300:
            raise ValueError("Puntos insuficientes para el ajuste")
        for r in range(3):
            if r != c:
                f = a[r][c] / a[c][c]
                for k in range(c, 4):
                    a[r][k] -= f * a[c][k]
    return [a[i][3] / a[i][i] for i in range(3)]


def _junction_cjo(c_at_v: float, v: float, vj: float = 0.75, m: float = 0.5) -> float:
    """Capacidad a 0 V a partir de la medida a tensión inversa v."""
    return c_at_v * (1 + v / vj) ** m


def fit_diode(v: dict) -> tuple[dict, list[str]]:
    est: list[str] = []
    pts = v.get("vf_points") or []
    if not pts:
        _need(v, "vf", "if_vf")
        pts = [[v["if_vf"], v["vf"]]]
    is_, n, rs = fit_diode_points(pts, n_default=float(v.get("n_hint", 1.0)))
    if len(pts) < 3:
        est.append("rs=0: harían falta 3 puntos de la curva If-Vf para ajustarla")
    p = {"is": is_, "n": n, "rs": rs}
    if v.get("cj") is not None:
        p["cjo"] = _junction_cjo(float(v["cj"]), float(v.get("vr_cj", 0)), 0.7, 0.5)
        p["vj"], p["m"] = 0.7, 0.5
    if v.get("vz") is not None:
        p["bv"] = float(v["vz"])
        p["ibv"] = float(v.get("iz", 5e-3))
    elif v.get("vrrm") is not None:
        p["bv"] = float(v["vrrm"]) * 1.1
        p["ibv"] = float(v.get("ir", 1e-6)) * 10
        est.append("bv = 1.1 × VRRM (el datasheet da la tensión máxima, no la de ruptura)")
    if v.get("trr") is not None:
        p["tt"] = float(v["trr"]) / 2
        est.append("tt = trr / 2 (aproximación; ajustar con la curva de recuperación)")
    return p, est


def checks_diode(model: str, p: dict, v: dict) -> list[Check]:
    out = []
    pts = v.get("vf_points") or [[v.get("if_vf"), v.get("vf")]]
    for i, (cur, vf) in enumerate(pts):
        out.append(Check(
            f"vf_{i}", f"Vf a {cur} A", float(vf), 0.03,
            f"""check
{model}
D1 a 0 KAI_DUT
I1 0 a DC {fmt(float(cur))}
.control
op
echo KAI value $&v(a)
.endc
.end
"""))
    if v.get("vz") is not None:
        iz = float(v.get("iz", 5e-3))
        out.append(Check(
            "vz", f"Vz a {iz} A", float(v["vz"]), 0.03,
            f"""check
{model}
D1 0 k KAI_DUT
I1 0 k DC {fmt(iz)}
.control
op
echo KAI value $&v(k)
.endc
.end
"""))
    return out


# ------------------------------------------------------------- MOSFET ----

def fit_mosfet(v: dict) -> tuple[dict, list[str]]:
    """Datasheet -> VDMOS de ngspice (Id = Kp/2·(Vgs-Vto)² en saturación).

    Método según la nota de extracción de Ian Hegglun para VDMOS, adaptado a
    la convención de ngspice; el ajuste fino de rd y de las capacidades lo
    hace después builder.refine() con ngspice.
    """
    _need(v, "rds_on", "vgs_rds_on")
    est: list[str] = []
    vto = _typ(v, "vgs_th")
    if vto is None:
        raise ValueError("Falta vgs_th (o vgs_th_min y vgs_th_max)")
    vto = abs(vto)
    rdson = float(v["rds_on"])
    vgs = abs(float(v["vgs_rds_on"]))
    id_r = abs(float(v.get("id_rds_on") or 1.0))
    vov = vgs - vto
    if vov <= 0:
        raise ValueError("vgs_rds_on debe ser mayor que vgs_th")

    rs = 0.1 * rdson
    if v.get("gfs") and v.get("id_gfs"):
        kp = float(v["gfs"]) ** 2 / (2 * abs(float(v["id_gfs"])))
    else:
        kp = 2.0 / (rdson * vov)  # canal ≈ 50 % de Rds(on)
        est.append("kp estimado con el canal = 50 % de Rds(on): falta gfs en el datasheet")
    # canal en triodo con la corriente de prueba: Id = Kp((Vov')Vds - Vds²/2)
    def channel_r(kp_: float) -> float:
        vov_eff = vov - id_r * rs
        disc = vov_eff ** 2 - 2 * id_r / kp_
        if disc <= 0:
            return float("inf")
        vds_ch = vov_eff - math.sqrt(disc)
        return vds_ch / id_r
    rd = rdson - rs - channel_r(kp)
    if rd < 0.05 * rdson:
        rd = 0.4 * rdson
        rs = 0.1 * rdson
        r_ch = rdson - rd - rs
        kp = 1 / (r_ch * (vov - id_r * rs)) * 1.05
        est.append("gfs no cuadra con Rds(on); se prioriza Rds(on)")
    p: dict = {"vto": vto, "kp": kp, "rd": rd, "rs": rs,
               "lambda": float(v.get("lambda", 0.01)), "ksubthres": 0.1}
    if v.get("polarity", "n") == "p":
        p = {"pchan": True, **p, "vto": -vto}
    if v.get("rg") is not None:
        p["rg"] = float(v["rg"])

    # capacidades (medidas a vds_cap, normalmente 25 V)
    if v.get("ciss") and v.get("crss") and v.get("coss"):
        ciss, coss, crss = (float(v[k]) for k in ("ciss", "coss", "crss"))
        vcap = abs(float(v.get("vds_cap", 25)))
        crss_low = v.get("crss_low")  # Crss a ~1 V, leída de la curva
        p["cgdmin"] = crss
        if crss_low:
            p["cgdmax"] = float(crss_low)
        else:
            p["cgdmax"] = 5 * crss
            est.append("cgdmax = 5 × Crss: leer Crss a 1 V de la curva C-Vds para afinarlo")
        p["a"] = 0.3
        p["cgs"] = max(ciss - crss, 1e-15)
        p["cjo"] = _junction_cjo(max(coss - crss, 1e-15), vcap)
        p["vj"], p["m"] = 0.75, 0.5
    else:
        est.append("sin capacidades: el modelo sirve para DC, no para conmutación")

    # diodo de cuerpo
    if v.get("vsd") and v.get("is_vsd"):
        is_, n, _ = fit_diode_points([[abs(float(v["is_vsd"])), abs(float(v["vsd"]))]],
                                     n_default=1.0 if v.get("polarity", "n") == "n" else 2.0)
        p["is"], p["n"] = is_, n
        p["rb"] = 0.0
    if v.get("vds_max"):
        p["bv"] = abs(float(v["vds_max"]))
    if v.get("trr"):
        p["tt"] = float(v["trr"]) / 2
        est.append("tt = trr / 2 (aproximación)")
    return p, est


def _mos_sign(p: dict) -> int:
    return -1 if p.get("pchan") else 1


def checks_mosfet(model: str, p: dict, v: dict) -> list[Check]:
    s = _mos_sign(p)
    out: list[Check] = []
    vgs = abs(float(v["vgs_rds_on"]))
    idr = abs(float(v.get("id_rds_on") or 1.0))
    out.append(Check(
        "rds_on", f"Rds(on) a Vgs={vgs} V e Id={idr} A", float(v["rds_on"]), 0.03,
        f"""check
{model}
M1 d g 0 KAI_DUT
Vg g 0 {fmt(s * vgs)}
I1 0 d DC {fmt(s * idr)}
.control
op
echo KAI value $&v(d)
.endc
.end
""", transform=lambda vd, i=idr: abs(vd) / i))
    if v.get("gfs") and v.get("id_gfs"):
        idg = abs(float(v["id_gfs"]))
        vds = abs(float(v.get("vds_gfs", 10)))
        out.append(Check(
            "gfs", f"gfs a Id={idg} A", float(v["gfs"]), 0.15,
            f"""check
{model}
M1 d g 0 KAI_DUT
Vd d 0 {fmt(s * vds)}
Vg g 0 0
.control
dc Vg 0 {fmt(s * 20)} {fmt(s * 0.001)}
let id = abs(i(Vd))
let gm = abs(deriv(id))
meas dc gmv find gm when id={fmt(idg)}
echo KAI value $&gmv
.endc
.end
"""))
    for k, (vg, idp) in enumerate(v.get("transfer_points") or []):
        vds = abs(float(v.get("vds_transfer", 10)))
        out.append(Check(
            f"transfer_{k}", f"Id a Vgs={vg} V (curva de transferencia)", abs(float(idp)), 0.25,
            f"""check
{model}
M1 d g 0 KAI_DUT
Vd d 0 {fmt(s * vds)}
Vg g 0 {fmt(s * abs(float(vg)))}
.control
op
echo KAI value $&i(Vd)
.endc
.end
""", transform=abs))
    if v.get("ciss") and v.get("crss") and v.get("coss"):
        vcap = abs(float(v.get("vds_cap", 25)))
        f = 1e6
        w = 2 * math.pi * f
        # Ciss: AC en la puerta, drenador fijo en DC
        out.append(Check("ciss", f"Ciss a Vds={vcap} V", float(v["ciss"]), 0.1, f"""check
{model}
M1 d g 0 KAI_DUT
Vd d 0 {fmt(s * vcap)}
Vg g 0 DC 0 AC 1
.control
ac lin 1 {f:g} {f:g}
let cap = abs(imag(i(Vg)))/{w:.9g}
echo KAI value $&cap
.endc
.end
"""))
        out.append(Check("crss", f"Crss a Vds={vcap} V", float(v["crss"]), 0.15, f"""check
{model}
M1 d g 0 KAI_DUT
Vd d 0 {fmt(s * vcap)}
Vg g 0 DC 0 AC 1
.control
ac lin 1 {f:g} {f:g}
let cap = abs(imag(i(Vd)))/{w:.9g}
echo KAI value $&cap
.endc
.end
"""))
        out.append(Check("coss", f"Coss a Vds={vcap} V", float(v["coss"]), 0.15, f"""check
{model}
M1 d g 0 KAI_DUT
Vd d 0 DC {fmt(s * vcap)} AC 1
Vg g 0 0
.control
ac lin 1 {f:g} {f:g}
let cap = abs(imag(i(Vd)))/{w:.9g}
echo KAI value $&cap
.endc
.end
"""))
    if v.get("vsd") and v.get("is_vsd"):
        isd = abs(float(v["is_vsd"]))
        out.append(Check("vsd", f"Vsd del diodo de cuerpo a {isd} A", abs(float(v["vsd"])), 0.05,
                         f"""check
{model}
M1 d 0 0 KAI_DUT
I1 d 0 DC {fmt(s * isd)}
.control
op
echo KAI value $&v(d)
.endc
.end
""", transform=abs))
    return out


# ---------------------------------------------------------------- BJT ----

def fit_bjt(v: dict) -> tuple[dict, list[str]]:
    _need(v, "hfe", "ic_hfe")
    est: list[str] = []
    ic = abs(float(v["ic_hfe"]))
    vce = abs(float(v.get("vce_hfe", 5)))
    vaf = float(v.get("vaf", 100))
    if "vaf" not in v:
        est.append("vaf = 100 V (típico): leer la pendiente de la curva Ic-Vce para afinarlo")
    bf = float(v["hfe"]) / (1 + vce / vaf)
    if v.get("vbe_on") and v.get("ic_vbe"):
        is_ = abs(float(v["ic_vbe"])) / math.exp(abs(float(v["vbe_on"])) / VT)
    else:
        is_ = ic / math.exp(0.65 / VT)
        est.append("is estimado con Vbe = 0,65 V: falta Vbe(on) en el datasheet")
    p: dict = {"is": is_, "bf": bf, "vaf": vaf, "nf": 1.0, "br": float(v.get("br", 1))}
    if v.get("vce_sat") and v.get("ic_sat"):
        p["rc"] = max((abs(float(v["vce_sat"])) - 0.05) / abs(float(v["ic_sat"])), 0.0)
    if v.get("hfe_high") and v.get("ic_hfe_high"):
        # caída de beta a alta corriente: beta ≈ bf / (1 + Ic/Ikf)
        ratio = bf / float(v["hfe_high"]) - 1
        if ratio > 0:
            p["ikf"] = abs(float(v["ic_hfe_high"])) / ratio
    if v.get("cob"):
        p["cjc"] = float(v["cob"])
    if v.get("cib"):
        p["cje"] = float(v["cib"])
    if v.get("ft"):
        p["tf"] = 1 / (2 * math.pi * float(v["ft"]))
        est.append("tf = 1/(2π·fT), sin descontar las capacidades")
    return p, est


def checks_bjt(model: str, p: dict, v: dict, pnp: bool) -> list[Check]:
    s = -1 if pnp else 1
    ic = abs(float(v["ic_hfe"]))
    vce = abs(float(v.get("vce_hfe", 5)))
    out = [Check("hfe", f"hFE a Ic={ic} A, Vce={vce} V", float(v["hfe"]), 0.1, f"""check
{model}
Q1 c b 0 KAI_DUT
Vc c 0 {fmt(s * vce)}
Vb b 0 0.6
.control
dc Vb {fmt(s * 0.3)} {fmt(s * 1.2)} {fmt(s * 0.0005)}
let icv = abs(i(Vc))
let ibv = abs(i(Vb))
let hfe = icv/ibv
meas dc h find hfe when icv={fmt(ic)}
echo KAI value $&h
.endc
.end
""")]
    if v.get("vbe_on") and v.get("ic_vbe"):
        icb = abs(float(v["ic_vbe"]))
        out.append(Check("vbe_on", f"Vbe a Ic={icb} A", abs(float(v["vbe_on"])), 0.03, f"""check
{model}
Q1 c b 0 KAI_DUT
Vc c 0 {fmt(s * vce)}
Vb b 0 0.6
.control
dc Vb {fmt(s * 0.3)} {fmt(s * 1.2)} {fmt(s * 0.0005)}
let icv = abs(i(Vc))
meas dc vb find v(b) when icv={fmt(icb)}
echo KAI value $&vb
.endc
.end
""", transform=abs))
    return out


# ---------------------------------------------------- amplificador op ----

def fit_opamp(v: dict) -> tuple[dict, list[str]]:
    _need(v, "gbw")
    est: list[str] = []
    aol = 10 ** (float(v.get("aol_db", 100)) / 20)
    if "aol_db" not in v:
        est.append("Aol = 100 dB (típico)")
    sr = float(v.get("slew_rate", 0.5e6))  # V/s
    if "slew_rate" not in v:
        est.append("slew rate = 0,5 V/µs (típico)")
    c = 1e-9
    fp = float(v["gbw"]) / aol
    r = 1 / (2 * math.pi * fp * c)
    return {
        "gm": aol / r, "r1": r, "c1": c, "islew": sr * c,
        "vos": float(v.get("vos", 0)), "ib": float(v.get("ib", 0)),
        "rin": float(v.get("rin", 1e12)), "rout": float(v.get("rout", 50)),
        "headroom": float(v.get("output_headroom", 0.1)),
        "iq": float(v.get("iq", 0)),
    }, est


def render_opamp(name: str, p: dict) -> str:
    return f"""* Amplificador operacional de un polo (modelo general de la familia opamp)
* pines: entrada+ entrada- alimentación+ alimentación- salida
.subckt {name} inp inn vcc vee out
Rin inp inn {fmt(p['rin'])}
Ibp inp 0 {fmt(p['ib'])}
Ibn inn 0 {fmt(p['ib'])}
Iq vcc vee {fmt(p['iq'])}
Vos inp inx {fmt(p['vos'])}
G1 0 n1 cur={{max(min({fmt(p['gm'])}*(v(inx)-v(inn)), {fmt(p['islew'])}), -{fmt(p['islew'])})}}
R1 n1 0 {fmt(p['r1'])}
C1 n1 0 {fmt(p['c1'])}
B2 no 0 V={{max(min(v(n1), v(vcc)-{fmt(p['headroom'])}), v(vee)+{fmt(p['headroom'])})}}
Ro no out {fmt(p['rout'])}
.ends {name}
"""


def checks_opamp(model: str, p: dict, v: dict) -> list[Check]:
    gbw = float(v["gbw"])
    head = f"""check
{model}
Vp vcc 0 15
Vn vee 0 -15
"""
    vos = fmt(float(p.get("vos", 0)))  # se compensa el offset para no saturar en lazo abierto
    out = [Check("gbw", f"ganancia 1 a {gbw:g} Hz (GBW)", 1.0, 0.1, head + f"""Vi inp 0 DC {vos} AC 1
X1 inp 0 vcc vee out KAI_DUT
Rl out 0 10k
.control
op
ac lin 1 {gbw:g} {gbw:g}
let gain = abs(v(out))
echo KAI value $&gain
.endc
.end
""")]
    if v.get("slew_rate"):
        sr = float(v["slew_rate"])
        out.append(Check("slew_rate", "slew rate en seguidor", sr, 0.15, head + f"""Vi inp 0 PULSE(-5 5 1u 1n 1n 100u 200u)
X1 inp out vcc vee out KAI_DUT
Rl out 0 10k
.control
tran 10n 40u
meas tran t1 when v(out)=-2 rise=1
meas tran t2 when v(out)=2 rise=1
let sr = 4/(t2-t1)
echo KAI value $&sr
.endc
.end
"""))
    return out


# ------------------------------------------------------------ regulador ----

def fit_ldo(v: dict) -> tuple[dict, list[str]]:
    _need(v, "vout")
    est = ["límite de corriente y PSRR no modelados todavía"]
    vdrop = float(v.get("dropout", 0.3))
    iref = float(v.get("i_dropout", v.get("iout_max", 0.1)))
    if "dropout" not in v:
        est.append("dropout = 0,3 V (típico)")
    return {"vout": float(v["vout"]), "rdrop": vdrop / iref, "iq": float(v.get("iq", 1e-4))}, est


def render_ldo(name: str, p: dict) -> str:
    return f"""* Regulador lineal LDO (modelo general de la familia ldo)
* pines: entrada tierra salida
.subckt {name} in gnd out
Bin in gnd I={{max(i(Vsense), 0) + {fmt(p['iq'])}}}
Breg nreg gnd V={{max(0, min({fmt(p['vout'])}, v(in,gnd) - {fmt(p['rdrop'])}*max(i(Vsense), 0)))}}
Vsense nreg out 0
.ends {name}
"""


def checks_ldo(model: str, p: dict, v: dict) -> list[Check]:
    vout = float(v["vout"])
    iref = float(v.get("i_dropout", v.get("iout_max", 0.1)))
    vin = vout + 2
    out = [Check("vout", f"Vout con Vin={vin} V y {iref} A", vout, 0.02, f"""check
{model}
Vi in 0 {fmt(vin)}
X1 in 0 out KAI_DUT
Il out 0 DC {fmt(iref)}
.control
op
echo KAI value $&v(out)
.endc
.end
""")]
    if v.get("iq"):
        out.append(Check("iq", "corriente de reposo sin carga", float(v["iq"]), 0.05, f"""check
{model}
Vi in 0 {fmt(vin)}
X1 in 0 out KAI_DUT
.control
op
let iin = abs(i(Vi))
echo KAI value $&iin
.endc
.end
"""))
    return out


# ------------------------------------------------------------ catálogo ----

_DIODE_FIELDS = [
    Field("vf", "V", "Tensión directa típica (Electrical Characteristics)"),
    Field("if_vf", "A", "Corriente a la que se mide vf"),
    Field("vf_points", "[A, V]", "Puntos de la curva If-Vf a 25 °C, de corriente baja a alta "
          "(3 o más permiten ajustar Rs)", kind="points"),
    Field("vrrm", "V", "Tensión inversa máxima repetitiva"),
    Field("ir", "A", "Corriente inversa a VRRM"),
    Field("vz", "V", "Tensión Zener (solo Zener)"),
    Field("iz", "A", "Corriente a la que se mide vz"),
    Field("cj", "F", "Capacidad de la unión"),
    Field("vr_cj", "V", "Tensión inversa a la que se mide cj"),
    Field("trr", "s", "Tiempo de recuperación inversa"),
    Field("n_hint", "", "Factor de idealidad sugerido (Schottky ≈ 1,05)"),
]

_MOS_FIELDS = [
    Field("polarity", "", "'n' o 'p'", required=True, kind="text"),
    Field("vds_max", "V", "Vds máxima (Absolute Maximum Ratings)", required=True),
    Field("id_max", "A", "Corriente de drenador continua a 25 °C"),
    Field("vgs_th", "V", "Umbral típico; si no hay típico usa vgs_th_min y vgs_th_max",
          required=True),
    Field("rds_on", "ohm", "Rds(on) típica a la Vgs indicada", required=True),
    Field("vgs_rds_on", "V", "Vgs de la medida de rds_on", required=True),
    Field("id_rds_on", "A", "Id de la medida de rds_on", required=True),
    Field("gfs", "S", "Transconductancia directa"),
    Field("id_gfs", "A", "Id de la medida de gfs"),
    Field("vds_gfs", "V", "Vds de la medida de gfs"),
    Field("transfer_points", "[V, A]", "Puntos (Vgs, Id) de la curva de transferencia a 25 °C",
          kind="points"),
    Field("vds_transfer", "V", "Vds de la curva de transferencia"),
    Field("ciss", "F", "Capacidad de entrada"),
    Field("coss", "F", "Capacidad de salida"),
    Field("crss", "F", "Capacidad de transferencia inversa"),
    Field("vds_cap", "V", "Vds a la que se miden las capacidades (suele ser 25 V)"),
    Field("crss_low", "F", "Crss a Vds ≈ 1 V leída de la curva C-Vds"),
    Field("rg", "ohm", "Resistencia interna de puerta"),
    Field("vsd", "V", "Tensión directa del diodo de cuerpo"),
    Field("is_vsd", "A", "Corriente de la medida de vsd"),
    Field("trr", "s", "Recuperación inversa del diodo de cuerpo"),
]

_BJT_FIELDS = [
    Field("vceo", "V", "Vceo máxima", required=True),
    Field("ic_max", "A", "Corriente de colector máxima"),
    Field("hfe", "", "hFE típica", required=True),
    Field("ic_hfe", "A", "Ic de la medida de hfe", required=True),
    Field("vce_hfe", "V", "Vce de la medida de hfe"),
    Field("hfe_high", "", "hFE a corriente alta (para la caída de beta)"),
    Field("ic_hfe_high", "A", "Ic de la medida de hfe_high"),
    Field("vbe_on", "V", "Vbe(on) típica"),
    Field("ic_vbe", "A", "Ic de la medida de vbe_on"),
    Field("vce_sat", "V", "Vce(sat)"),
    Field("ic_sat", "A", "Ic de la medida de vce_sat"),
    Field("vaf", "V", "Tensión de Early, de la pendiente de Ic-Vce"),
    Field("ft", "Hz", "Frecuencia de transición"),
    Field("cob", "F", "Capacidad de salida (colector-base)"),
    Field("cib", "F", "Capacidad de entrada (emisor-base)"),
]

_OPAMP_FIELDS = [
    Field("gbw", "Hz", "Producto ganancia-ancho de banda", required=True),
    Field("aol_db", "dB", "Ganancia en lazo abierto"),
    Field("slew_rate", "V/s", "Slew rate (1 V/µs = 1e6 V/s)"),
    Field("vos", "V", "Tensión de offset de entrada"),
    Field("ib", "A", "Corriente de polarización de entrada"),
    Field("rin", "ohm", "Resistencia de entrada diferencial"),
    Field("rout", "ohm", "Resistencia de salida en lazo abierto"),
    Field("output_headroom", "V", "Distancia de la salida a cada riel (rail-to-rail ≈ 0,05)"),
    Field("iq", "A", "Corriente de alimentación por amplificador"),
    Field("supply_min", "V", "Alimentación total mínima"),
    Field("supply_max", "V", "Alimentación total máxima"),
]

_LDO_FIELDS = [
    Field("vout", "V", "Tensión de salida (versión fija)", required=True),
    Field("dropout", "V", "Tensión de dropout"),
    Field("i_dropout", "A", "Corriente de la medida de dropout"),
    Field("iout_max", "A", "Corriente de salida máxima"),
    Field("iq", "A", "Corriente de reposo"),
    Field("vin_max", "V", "Tensión de entrada máxima"),
]

FAMILIES: dict[str, Family] = {}


def _add(f: Family) -> None:
    FAMILIES[f.id] = f


_add(Family("diode", "Diodo (rectificador, Schottky, Zener, LED)", "model", "D", "D", "",
            ["A", "K"], _DIODE_FIELDS, ["vf", "vrrm", "vz"], fit_diode, checks_diode,
            notes=["Para un LED usa vf_points de su curva y n_hint ≈ 2."]))
_add(Family("nmos", "MOSFET de potencia canal N", "model", "VDMOS", "NMOS", "VDMOS",
            ["D", "G", "S"], _MOS_FIELDS, ["vds_max", "rds_on", "vgs_th", "ciss"],
            fit_mosfet, checks_mosfet))
_add(Family("pmos", "MOSFET de potencia canal P", "model", "VDMOS", "PMOS", "VDMOS",
            ["D", "G", "S"], _MOS_FIELDS, ["vds_max", "rds_on", "vgs_th", "ciss"],
            lambda v: fit_mosfet({**v, "polarity": "p"}), checks_mosfet,
            notes=["Escribe los valores en módulo (sin signo); polarity = 'p'."]))
_add(Family("npn", "Transistor bipolar NPN", "model", "NPN", "NPN", "GUMMELPOON",
            ["C", "B", "E"], _BJT_FIELDS, ["vceo", "hfe", "ic_max", "ft"], fit_bjt,
            lambda m, p, v: checks_bjt(m, p, v, False)))
_add(Family("pnp", "Transistor bipolar PNP", "model", "PNP", "PNP", "GUMMELPOON",
            ["C", "B", "E"], _BJT_FIELDS, ["vceo", "hfe", "ic_max", "ft"], fit_bjt,
            lambda m, p, v: checks_bjt(m, p, v, True),
            notes=["Escribe los valores en módulo (sin signo)."]))
_add(Family("opamp", "Amplificador operacional (modelo de un polo)", "subckt", "SUBCKT",
            "SUBCKT", "", ["inp", "inn", "vcc", "vee", "out"], _OPAMP_FIELDS,
            ["gbw", "slew_rate", "vos", "output_headroom"], fit_opamp, checks_opamp,
            render_subckt=render_opamp))
_add(Family("ldo", "Regulador lineal LDO de salida fija", "subckt", "SUBCKT", "SUBCKT", "",
            ["in", "gnd", "out"], _LDO_FIELDS, ["vout", "dropout", "iout_max"], fit_ldo,
            checks_ldo, render_subckt=render_ldo))


def _no_formula(*_args):
    raise ValueError("La familia chip no tiene fórmula: su modelo va en body y sus pruebas en tests")


# Cualquier otro integrado: el modelo lo escribe la IA (ver chip.py).
_add(Family("chip", "Integrado con su comportamiento escrito desde el datasheet (drivers de motor, "
            "convertidores, sensores, puertas, comparadores...)", "subckt", "SUBCKT", "SUBCKT", "",
            [], [], [], _no_formula, _no_formula, render_subckt=_no_formula))


def get_family(family_id: str) -> Family:
    try:
        return FAMILIES[family_id]
    except KeyError:
        raise KeyError(f"Familia desconocida: {family_id}. Hay: {', '.join(FAMILIES)}") from None
