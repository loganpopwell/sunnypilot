"""
Low-speed longitudinal guard for gas-interceptor Toyotas (Logan's 2019 Corolla, smartDSU + pedal).

Fixes the post-gas-override surge and adds earlier braking for short stop-and-go moves.
Validated offline on December 19-20, 2026 against recorded handoffs and a fitted stop model
(the "confirm" variant in the bench study). Behaviour:

* Positive acceleration below 13 m/s is rate limited (0.7-2.1 m/s^3) and capped (0.76-1.5 m/s^2),
  starting from zero every time longitudinal control (re)activates, e.g. after a gas override.
  Reductions in the request are never delayed.
* Once a lead has been tracked this engagement and then disappears below 13 m/s, positive demand is
  withheld (the car coasts or brakes) until the lead returns or the driver overrides with gas.
* Below 8.5 m/s, after five consistent radar range updates, the request is bounded by a clearance
  margin so the car starts braking earlier for a slow or stopped lead. Extra braking ramps in at
  2.5 m/s^3 and is limited to -2 m/s^2 (-0.85 m/s^2 minimum when the lead is stopped within 5.2 m).

The guard only ever lowers the request (output <= input).
"""
import numpy as np

from openpilot.common.realtime import DT_CTRL

GUARD_MAX_SPEED = 13.          # m/s, end of the interceptor blend (~29 mph)
BRAKE_GUARD_MAX_SPEED = 8.5    # m/s, ~19 mph
CONFIRM_UPDATES = 5            # consistent radarState updates before extra braking
CONSISTENT_RANGE_STEP = 0.85   # m between radarState updates
EXTRA_BRAKE_RATE = 2.5         # m/s^3


class InterceptorGuard:
  def __init__(self):
    self.reset()

  def reset(self):
    self.prev_accel = 0.
    self.lead_seen = False
    self.consistent = 0
    self.prior_d = None

  def update_lead(self, lead_one):
    """Call once per new radarState message."""
    visible = bool(lead_one.present)
    if visible and self.prior_d is not None and abs(lead_one.dRel - self.prior_d) < CONSISTENT_RANGE_STEP:
      self.consistent += 1
    else:
      self.consistent = 0
    self.prior_d = float(lead_one.dRel) if visible else None
    self.lead_seen = self.lead_seen or visible

  def update(self, long_active: bool, v_ego: float, raw_accel: float, lead_one) -> float:
    if not long_active:
      self.reset()
      return raw_accel

    visible = bool(lead_one.present)
    missing = self.lead_seen and not visible
    req = raw_accel

    if raw_accel > 0. and v_ego < GUARD_MAX_SPEED:
      f = min(1., max(0., (v_ego - 6.) / 7.))
      req = min(raw_accel, max(0., self.prev_accel) + DT_CTRL * (0.7 + 1.4 * f), 0.76 + 0.74 * f)
      if missing:
        req = 0.

    if visible and v_ego < BRAKE_GUARD_MAX_SPEED and self.consistent >= CONFIRM_UPDATES:
      d = float(lead_one.dRel)
      u = max(0., float(lead_one.vLead))
      margin = d - 4. - v_ego * 1.1 - v_ego * v_ego / 4. + u * u / 8.
      bound = min(1.5, max(-2., margin * 0.55))
      if u < 0.3 and d < 5.2:
        bound = min(bound, -0.85)
      if bound < req:
        req = min(req, max(bound, min(self.prev_accel, 0.) - DT_CTRL * EXTRA_BRAKE_RATE))

    req = float(min(req, raw_accel))
    if not np.isfinite(req):
      req = min(0., raw_accel) if np.isfinite(raw_accel) else 0.
    self.prev_accel = req
    return req
