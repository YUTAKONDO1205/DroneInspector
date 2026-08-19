#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E11 -- six-degree-of-freedom virtual flight through the inspection corridor.

WHY THIS EXISTS
---------------
E6 closed the loop around vehicle *kinematics*.  Its own limitations section names
two gaps that this experiment removes:

  (a) "The vehicle model is the supplementary study's, and that study is
      assumption-based."  The arrest is a 1-D acceleration profile, not a vehicle:
      there is no attitude, so the camera cannot point anywhere but straight at the
      wall, and lateral/vertical excursions do not exist.
  (b) "The body-rate disturbance has no spectrum in the study and is swept here."
      omega supplies up to 57% of the image smear in E6's own accounting, and it
      was an exogenous knob drawn from a half-normal chosen for convenience.

E11 replaces both with a rigid body flown by a cascaded controller through a
turbulence field, so the camera pose -- position AND attitude -- follows from
mechanics, and omega becomes the closed-loop response of an airframe rather than a
swept input.

WHY NOT DRYDEN
--------------
The obvious move is MIL-F-8785C (Dryden).  It is the wrong model here and using it
would be worse than what E6 did: Dryden is an atmospheric model whose integral
scale lengths are hundreds of metres, describing an aircraft in free air.  This
vehicle is inside a 1.5 m bore, where the disturbance is rotor-wash recirculation
in a confined duct and the turbulence integral scale is set by the duct diameter.
The supplementary study already characterises exactly that regime, and E11 uses the
study's own numbers:

    u_ret  = 0.3011 m/s   recirculation velocity at D_bore = 1.5 m   [DERIVED]
    D_bore = 1.5 m        bore diameter                              [ASSUMED]
    v_jit  = 0.15 m/s     velocity jitter                            [ASSUMED]

The velocity field seen by the vehicle is an Ornstein-Uhlenbeck process with RMS
u_ret and integral scale D_bore.  The moment disturbance comes from the velocity
*difference* across the rotor span, which in the inertial subrange scales as
(b/Lambda)^(1/3) -- so the rotational disturbance is derived from the same field
and the same two constants, not introduced separately.

NEW CONSTANTS, AND WHERE THEY COME FROM
---------------------------------------
  * rotor radius and arm are DERIVED from the study's own blockage ratio
    sigma_rotor = 0.0287 at D_bore = 1.5 m: the disc area is fixed by the study,
    which fixes a four-rotor machine's radius and hence its arm.
  * inertia is DERIVED from that arm with a point-rotor model.
  * mass is ASSUMED and SWEPT; the manifest reports how conclusions move over the
    sweep instead of quoting one mass.
  * controller gains are SOLVED so the no-turbulence arrest reproduces the study's
    published x_stop and t_dec.  That is asserted before any result is produced.

WHAT IS NOT NEW
---------------
Perception is not re-derived.  Smear in pixels indexes the same measured
blur-response surface (`results/blur_response_*.csv`), and the supervisor semantics
are the paper's: q gate OR decision margin, N_max = 2 retries, latched termination,
consume-once, retained tuple is the best-q frame of the episode.

Outputs
-------
  results/flight6dof_runs.csv       one row per (arm, compute, mass, turbulence)
  results/flight6dof_stations.csv   per-station trace for the reference arms
  results/flight6dof.json           manifest, validation gates, derived omega stats

Usage
-----
    python tools\flight6dof.py             # full sweep
    python tools\flight6dof.py --quick     # reference configuration only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
PARAMS = ROOT / "params" / "flight_params.json"

G = 9.80665
DT = 0.002                 # integrator step, s
MASS_SWEEP = (0.6, 0.9, 1.2)
TURB_SCALE = (0.0, 0.5, 1.0, 2.0)     # multiples of the study's u_ret


# --------------------------------------------------------------------------- #
def load_params() -> dict:
    p = json.loads(PARAMS.read_text(encoding="utf-8"))
    return {r["symbol"]: r for r in p["parameters"]}


def pv(par: dict, name: str) -> float:
    return float(par[name]["value"])


# --------------------------------------------------------------------------- #
# vehicle, derived from the study's blockage ratio
# --------------------------------------------------------------------------- #
@dataclass
class Vehicle:
    mass: float
    arm: float
    rotor_r: float
    Jxx: float
    Jyy: float
    Jzz: float
    tau_d: float           # gust coupling time constant, s; solved from v_jit


def make_vehicle(par: dict, mass: float) -> Vehicle:
    D_bore = pv(par, "D_bore")
    sigma_rotor = pv(par, "sigma_rotor_D1p5")
    tau_v = pv(par, "tau_v")

    A_tunnel = math.pi * (D_bore / 2.0) ** 2
    A_rotor = sigma_rotor * A_tunnel / 4.0
    r = math.sqrt(A_rotor / math.pi)
    arm = r * math.sqrt(2.0)               # quad-X, non-overlapping discs

    m_rotor = 0.15 * mass                  # rotor+motor+boom share
    Jxx = Jyy = 2.0 * m_rotor * arm ** 2
    Jzz = 4.0 * m_rotor * arm ** 2

    # Gust coupling time constant tau_d.  This is NOT free: it is solved so that
    # the velocity jitter this model produces under the study's own recirculation
    # velocity equals the study's own v_jit.  Quasi-statically (the duct eddy
    # correlation time Lambda/u_ret is long against the control loop),
    #     v_rms / u_ret = tau_v / tau_d      =>   tau_d = tau_v * u_ret / v_jit
    # so both the arrest envelope and the jitter come from the study, and nothing
    # here is tuned to make a result come out.
    u_ret = pv(par, "u_ret_D1p5")
    v_jit = pv(par, "v_jit")
    tau_d = tau_v * u_ret / v_jit
    return Vehicle(mass, arm, r, Jxx, Jyy, Jzz, tau_d)


# --------------------------------------------------------------------------- #
# confined-duct turbulence
# --------------------------------------------------------------------------- #
class DuctTurbulence:
    """Ornstein-Uhlenbeck gust field with the duct's own scale.

    RMS is the study's recirculation velocity u_ret; the integral scale is the bore
    diameter, so the correlation time is Lambda/u_ret.  The moment disturbance is
    the velocity difference across the rotor span, scaled into the inertial
    subrange as (b/Lambda)^(1/3): one field, one pair of constants, both from the
    study.
    """

    def __init__(self, sigma_v: float, lam: float, span: float,
                 dt: float, rng: np.random.Generator):
        self.sigma = sigma_v
        self.dt = dt
        self.rng = rng
        self.tau = lam / sigma_v if sigma_v > 0 else 1.0
        self.span_ratio = (span / lam) ** (1.0 / 3.0) if lam > 0 else 0.0
        self.v = np.zeros(3)
        self.dv = np.zeros(3)
        # exact OU update coefficients
        self.a = math.exp(-dt / self.tau)
        self.b = sigma_v * math.sqrt(1.0 - self.a ** 2)

    def step(self) -> tuple[np.ndarray, np.ndarray]:
        if self.sigma <= 0:
            return self.v, self.dv
        self.v = self.a * self.v + self.b * self.rng.standard_normal(3)
        self.dv = self.a * self.dv + self.b * self.span_ratio * self.rng.standard_normal(3)
        return self.v, self.dv


# --------------------------------------------------------------------------- #
# quaternion helpers
# --------------------------------------------------------------------------- #
def q_mul(a, b):
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return np.array([w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
                     w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
                     w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
                     w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2])


def q_to_R(q):
    w, x, y, z = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


# --------------------------------------------------------------------------- #
# 6-DOF vehicle state and one integration step
# --------------------------------------------------------------------------- #
@dataclass
class State:
    p: np.ndarray            # inertial position, m (x along corridor)
    v: np.ndarray            # inertial velocity, m/s
    q: np.ndarray            # body->inertial quaternion
    w: np.ndarray            # body rates, rad/s


def step_6dof(st: State, veh: Vehicle, v_cmd: float, gust: np.ndarray,
              gust_grad: np.ndarray, gains: dict, dt: float) -> State:
    """One RK-free (semi-implicit Euler) step of the closed-loop vehicle."""
    R = q_to_R(st.q)

    # --- outer loop: velocity -> desired specific force ---------------------
    v_ref = np.array([v_cmd, 0.0, 0.0])
    a_des = gains["kv"] * (v_ref - st.v)
    a_max = gains["a_max"]
    horiz = a_des[:2]
    n = np.linalg.norm(horiz)
    if n > a_max:
        a_des[:2] = horiz * (a_max / n)
    a_des[2] = np.clip(a_des[2], -a_max, a_max)

    # thrust vector must cancel gravity and produce a_des
    f_des = veh.mass * (a_des + np.array([0.0, 0.0, G]))
    T = float(np.linalg.norm(f_des))
    if T < 1e-6:
        T, zb_des = 1e-6, np.array([0.0, 0.0, 1.0])
    else:
        zb_des = f_des / T

    # --- inner loop: attitude -> body-rate command --------------------------
    zb = R[:, 2]
    e = np.cross(zb, zb_des)                       # small-angle attitude error
    w_cmd = gains["katt"] * e
    tau_ctrl = gains["krate"] * (w_cmd - st.w)
    tau_ctrl = np.clip(tau_ctrl, -gains["tau_max"], gains["tau_max"])

    # --- disturbances --------------------------------------------------------
    # Translational: the gust enters as a specific force through the coupling
    # time constant.  There is deliberately no separate drag term -- the study's
    # tau_v already IS the closed-loop velocity response, so adding drag with the
    # same constant would double-count it and break the arrest envelope.
    a = (T * zb) / veh.mass - np.array([0.0, 0.0, G]) + gust / veh.tau_d

    # Rotational: the velocity difference across the rotor span acts on the two
    # arms differentially, so the moment is the same coupling applied over arm/2.
    J = np.array([veh.Jxx, veh.Jyy, veh.Jzz])
    tau_dist = veh.mass * (gust_grad / veh.tau_d) * (veh.arm * 0.5)
    wdot = (tau_ctrl + tau_dist - np.cross(st.w, J * st.w)) / J

    # --- integrate -----------------------------------------------------------
    w_new = st.w + dt * wdot
    v_new = st.v + dt * a
    p_new = st.p + dt * v_new
    dq = q_mul(st.q, np.array([1.0, 0.5 * dt * w_new[0],
                               0.5 * dt * w_new[1], 0.5 * dt * w_new[2]]))
    q_new = dq / max(np.linalg.norm(dq), 1e-12)
    return State(p_new, v_new, q_new, w_new)


ATT_BW = 20.0        # attitude loop bandwidth, rad/s  [ASSUMED-E11]


def solve_gains(par: dict, veh: Vehicle, att_scale: float = 1.0) -> dict:
    """Gains fixed by the study's own arrest envelope, not tuned by hand.

    kv = 1/tau_v and a_max = a_dec together reproduce the study's two-phase
    profile without being told to: the saturation corner sits at
    v_1 = a_dec * tau_v = 0.3 m/s, which is the study's own published v_1.

    att_scale multiplies the attitude/rate bandwidth.  At att_scale >> 1 the
    thrust vector reorients instantly and the model must collapse onto the
    study's kinematic arrest; that limit is the implementation's validation gate,
    and the gap at att_scale = 1 is a result, not an error.
    """
    a_dec = pv(par, "a_dec")
    tau_v = pv(par, "tau_v")
    J = np.array([veh.Jxx, veh.Jyy, veh.Jzz])
    return {
        "kv": 1.0 / tau_v,
        "a_max": a_dec,
        "katt": ATT_BW * att_scale,
        "krate": 12.0 * att_scale * J,
        "tau_max": 0.5 * veh.mass * G * veh.arm * max(1.0, att_scale),
    }


# --------------------------------------------------------------------------- #
# validation: the no-turbulence arrest must reproduce the study
# --------------------------------------------------------------------------- #
def measure_arrest(par: dict, veh: Vehicle, gains: dict) -> dict:
    """Fly at v_nom, command a stop, and measure against the study's own envelope.

    The comparison window is the study's own definition: the two-phase arrest runs
    for t_dec + t_settle, and x_stop is the distance covered in that window.  The
    interesting part is that nothing here was fitted to hit it -- the saturation
    corner falls out of the gains, since v_1 = a_dec * tau_v.
    """
    v_nom = pv(par, "v_nom")
    t_dec = pv(par, "t_dec")
    t_settle = pv(par, "t_settle")
    window = t_dec + t_settle

    # The step must resolve the fastest loop being integrated.  When the attitude
    # bandwidth is scaled up for the convergence gate, an unchanged 2 ms step
    # would be integrating a 0.4 ms time constant and the "fast limit" would be
    # numerical noise rather than a limit.
    dt = min(DT, 0.05 / max(gains["katt"], 1.0))

    st = State(np.zeros(3), np.array([v_nom, 0.0, 0.0]),
               np.array([1.0, 0.0, 0.0, 0.0]), np.zeros(3))
    zero = np.zeros(3)
    x0 = float(st.p[0])
    n = int(round(window / dt))
    v_at_tdec = None
    for k in range(n):
        st = step_6dof(st, veh, 0.0, zero, zero, gains, dt)
        if v_at_tdec is None and (k + 1) * dt >= t_dec:
            v_at_tdec = float(st.v[0])
    return {"x_stop_measured": float(st.p[0] - x0),
            "x_stop_published": pv(par, "x_stop"),
            "v_1_measured": v_at_tdec,
            "v_1_published": pv(par, "v_1"),
            "window_s": window, "dt_s": dt,
            "attitude_bw_rad_s": float(gains["katt"]),
            "v_residual": float(st.v[0])}


# --------------------------------------------------------------------------- #
# measured perception surface
# --------------------------------------------------------------------------- #
def load_blur_surface(corridor: str):
    """(uid, blur_px) -> (q_image, damage_score) from the measured sweep."""
    f = RESULTS / f"blur_response_{corridor}.csv"
    df = pd.read_csv(f)
    uids = sorted(df["uid"].unique())
    idx = {u: i for i, u in enumerate(uids)}
    levels = sorted(df["blur_px"].unique())
    lmin, lmax = int(min(levels)), int(max(levels))
    q = np.full((len(uids), lmax + 1), np.nan)
    s = np.full((len(uids), lmax + 1), np.nan)
    lab = np.zeros(len(uids), dtype=int)
    for r in df.itertuples(index=False):
        i = idx[r.uid]
        q[i, int(r.blur_px)] = r.q_image
        s[i, int(r.blur_px)] = r.damage_score
        lab[i] = int(r.label)
    if np.isnan(q[:, lmin:lmax + 1]).any():
        raise SystemExit(f"blur surface for {corridor} has holes")
    return uids, lab, q, s, lmin, lmax


# --------------------------------------------------------------------------- #
# camera footprint from the 6-DOF pose
# --------------------------------------------------------------------------- #
def footprint(st: State, d_s: float, gate_extent: float):
    """Where on the wall the gate patch actually lands, and how smeared it is.

    The wall is the plane y = +d_s_nominal.  The camera boresight is body +y.
    With attitude, the boresight pierces the wall away from the vehicle's own
    x-station, and the patch rotates.  E6 could only express the along-corridor
    offset; here the lateral and vertical offsets and the in-plane rotation exist.
    """
    R = q_to_R(st.q)
    bore = R[:, 1]                     # body +y in inertial frame
    if abs(bore[1]) < 1e-6:
        return None
    t = (d_s - st.p[1]) / bore[1]      # distance to the wall plane along the bore
    if t <= 0:
        return None
    hit = st.p + t * bore
    # in-plane axes of the sensor projected onto the wall
    ex = R[:, 0] - bore * np.dot(R[:, 0], bore)
    ez = R[:, 2] - bore * np.dot(R[:, 2], bore)
    nx = np.linalg.norm(ex)
    nz = np.linalg.norm(ez)
    if nx < 1e-9 or nz < 1e-9:
        return None
    ex /= nx
    ez /= nz
    yaw_in_plane = math.atan2(ex[2], ex[0])
    return {"x": float(hit[0]), "z": float(hit[2]), "range": float(t),
            "rot": float(yaw_in_plane), "extent": gate_extent}


def smear_pixels(st: State, d_s: float, t_exp: float, gsd: float) -> float:
    """Image-plane smear from the full velocity screw, not just forward speed.

    A surface point at range d along the boresight moves on the image plane at
    v_perp + omega x d.  E6 used the scalar (v + d_s*omega); with attitude both
    terms are vectors and the cross-product picks out the components that actually
    lie in the image plane.
    """
    R = q_to_R(st.q)
    bore = R[:, 1]
    ex = R[:, 0]
    ez = R[:, 2]
    r = d_s * bore
    vel = st.v + np.cross(q_to_R(st.q) @ st.w, r)
    u = float(np.dot(vel, ex))
    w = float(np.dot(vel, ez))
    return math.hypot(u, w) * t_exp / gsd


# --------------------------------------------------------------------------- #
# one station episode
# --------------------------------------------------------------------------- #
def fly_station(par, veh, gains, turb, uid_i, q_tab, s_tab, lmin, lmax,
                v_cmd, tau_dec, delta, margin_min, q_min, n_max, policy, st):
    """Fly to the next station, capture, and run the supervisor's retry loop.

    Returns (records, state, elapsed_s).  A record carries the retained tuple and
    the wall x-coordinate the tuple actually came from, so misattribution can be
    counted the way E6 counted it -- but with the footprint from the real pose.
    """
    d_s = pv(par, "d_s")
    t_exp = pv(par, "t_exp")
    gsd = pv(par, "GSD")
    gate = 227.0 * gsd

    def capture(state):
        L = smear_pixels(state, d_s, t_exp, gsd)
        Li = int(np.clip(round(L), lmin, lmax))
        fp = footprint(state, d_s, gate)
        return {"L_px": L, "L_idx": Li, "q": float(q_tab[uid_i, Li]),
                "s": float(s_tab[uid_i, Li]),
                "x_wall": fp["x"] if fp else float(state.p[0]),
                "z_wall": fp["z"] if fp else float(state.p[2]),
                "rot": fp["rot"] if fp else 0.0}

    def advance(seconds, v_target):
        nonlocal st
        n = max(1, int(round(seconds / DT)))
        wsum = 0.0
        for _ in range(n):
            g, gg = turb.step()
            st = step_6dof(st, veh, v_target, g, gg, gains, DT)
            wsum += float(np.linalg.norm(st.w))
        return n * DT, wsum / n

    elapsed = 0.0
    wbar = []

    first = capture(st)
    ordered_x = first["x_wall"]
    best = first
    attempts = 0
    # the verdict arrives tau_dec later; the vehicle keeps flying meanwhile
    dt_used, wm = advance(tau_dec, v_cmd)
    elapsed += dt_used
    wbar.append(wm)

    def referred(rec):
        return (rec["q"] < q_min) or (abs(rec["s"] - delta) < margin_min)

    escalated = False
    while referred(best) and attempts < n_max:
        attempts += 1
        if policy == "hold":
            dt_used, wm = advance(pv(par, "t_settle"), 0.0)
        else:                                   # back up to the ordered station
            dx = ordered_x - st.p[0]
            v_back = -abs(pv(par, "v_eg")) * 0.5 if dx < 0 else abs(pv(par, "v_eg")) * 0.5
            steps = 0
            wacc = 0.0
            while abs(ordered_x - st.p[0]) > 0.01 and steps < 4000:
                g, gg = turb.step()
                st = step_6dof(st, veh, v_back, g, gg, gains, DT)
                wacc += float(np.linalg.norm(st.w))
                steps += 1
            dt_used, wm = steps * DT, (wacc / steps if steps else 0.0)
        elapsed += dt_used
        wbar.append(wm)

        rec = capture(st)
        if rec["q"] > best["q"]:
            best = rec
        dt_used, wm = advance(tau_dec, v_cmd if policy == "hold" else 0.0)
        elapsed += dt_used
        wbar.append(wm)

    if referred(best):
        escalated = True

    overlap = max(0.0, 1.0 - abs(best["x_wall"] - ordered_x) / gate)
    return {
        "ordered_x": ordered_x, "retained_x": best["x_wall"],
        "overlap": overlap, "misattributed": int(overlap <= 0.0),
        "attempts": attempts, "escalated": int(escalated),
        "q": best["q"], "s": best["s"], "L_px": best["L_px"],
        "omega_mean": float(np.mean(wbar)) if wbar else 0.0,
        "elapsed": elapsed,
    }, st
