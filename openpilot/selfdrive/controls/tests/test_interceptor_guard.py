from types import SimpleNamespace as NS

import pytest

from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.toyota.interface import CarInterface
from opendbc.car.toyota.values import CAR
from opendbc.sunnypilot.car.toyota.gas_interceptor import GasInterceptorCarController, PEDAL_RISE_PER_SEND
from openpilot.selfdrive.controls.lib.interceptor_guard import InterceptorGuard

LongCtrlState = structs.CarControl.Actuators.LongControlState
NO_LEAD = NS(present=False, dRel=0., vLead=0.)


def lead(d, v_lead=0.):
  return NS(present=True, dRel=d, vLead=v_lead)


class TestInterceptorGuard:
  def test_handoff_ramps_from_zero(self):
    g = InterceptorGuard()
    g.update(False, 1.4, 1.5, NO_LEAD)  # gas override: inactive
    out = [g.update(True, 1.4, 1.5, NO_LEAD) for _ in range(200)]
    assert out[0] == pytest.approx(0.007)
    assert all(b >= a for a, b in zip(out, out[1:], strict=False))
    assert max(out) == pytest.approx(0.76)

  def test_never_raises_request_and_releases_immediately(self):
    g = InterceptorGuard()
    for _ in range(300):
      g.update(True, 3., 1.5, NO_LEAD)
    assert g.update(True, 3., -1.2, NO_LEAD) == -1.2
    for raw in (-3.5, -0.1, 0., 0.3, 1.5):
      assert g.update(True, 4., raw, lead(30., 4.)) <= raw

  def test_inactive_above_guard_speed(self):
    g = InterceptorGuard()
    assert g.update(True, 14., 1.5, NO_LEAD) == 1.5

  def test_lost_lead_withholds_positive_demand(self):
    g = InterceptorGuard()
    g.update_lead(lead(20., 3.))
    g.update(True, 3., 0.5, lead(20., 3.))
    g.update_lead(NO_LEAD)
    assert g.update(True, 3., 1.0, NO_LEAD) == 0.
    assert g.update(True, 3., -0.4, NO_LEAD) == -0.4
    g.update(False, 3., 0., NO_LEAD)  # driver gas override clears the hold
    assert g.update(True, 3., 1.0, NO_LEAD) > 0.

  def test_confirmed_stopped_lead_brakes_early(self):
    g = InterceptorGuard()
    out = []
    for _ in range(40):
      g.update_lead(lead(5.0))
      out.append(g.update(True, 1.5, 0.3, lead(5.0)))
    assert out[0] > 0.  # not yet confirmed
    assert out[-1] < -0.8
    assert min(out) >= -2.
    # positive demand is released at once; extra braking then ramps at <= 2.5 m/s^3
    assert all(b - a >= -0.025 - 1e-9 for a, b in zip(out, out[1:], strict=False) if a <= 0)

  def test_inconsistent_range_does_not_confirm(self):
    g = InterceptorGuard()
    for i in range(40):
      d = 5. if i % 2 else 30.
      g.update_lead(lead(d))
      assert g.update(True, 1.5, 0.3, lead(d)) >= 0.


def _corolla():
  fp = gen_empty_fingerprint()
  fp[0].update({0x201: 6, 0x2ff: 8})
  CP = CarInterface.get_params(CAR.TOYOTA_COROLLA, fp, [], True, False, False)
  CP_SP = CarInterface.get_params_sp(CP, CAR.TOYOTA_COROLLA, fp, [], True, False, False)
  assert CP_SP.enableGasInterceptor
  return CP, CP_SP


class TestCorollaPedalRamp:
  def test_ramp_and_release(self, monkeypatch):
    import opendbc.sunnypilot.car.toyota.gas_interceptor as gi
    monkeypatch.setattr(gi, 'create_gas_interceptor_command', lambda packer, gas, idx: gas)
    CP, CP_SP = _corolla()
    gc = GasInterceptorCarController(CP, CP_SP)
    sent = []
    for frame in range(0, 400):
      CC = structs.CarControl(longActive=True)
      CC.actuators.accel = 1.5
      CC.actuators.longControlState = LongCtrlState.pid
      sent += gc.create_gas_command(CC, NS(out=structs.CarState(vEgo=3.)), CC.actuators, None, frame)
    assert sent[0] == pytest.approx(PEDAL_RISE_PER_SEND)
    assert all(b - a <= PEDAL_RISE_PER_SEND + 1e-9 for a, b in zip(sent, sent[1:], strict=False))
    assert max(sent) <= 0.3
    CC = structs.CarControl(longActive=True)
    CC.actuators.accel = -0.5
    assert gc.create_gas_command(CC, NS(out=structs.CarState(vEgo=3.)), CC.actuators, None, 400) == [0.]
    CC = structs.CarControl(longActive=False)
    CC.actuators.accel = 1.5
    assert gc.create_gas_command(CC, NS(out=structs.CarState(vEgo=3.)), CC.actuators, None, 402) == [0.]
