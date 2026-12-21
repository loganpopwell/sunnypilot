"""Corolla TSS-P pre-fault is advisory; bad radar status and missing CAN still fault."""
import unittest
from types import SimpleNamespace

from opendbc.can import CANPacker
from opendbc.car import structs
from opendbc.car.toyota.radar_interface import RadarInterface
from opendbc.car.toyota.values import CAR
from openpilot.cereal import custom
from openpilot.selfdrive.car.card import Car


class TestCorollaRadar(unittest.TestCase):
  def setUp(self):
    self.radar = RadarInterface(structs.CarParams(carFingerprint=CAR.TOYOTA_COROLLA, radarUnavailable=False),
                                structs.CarParamsSP())
    self.packer = CANPacker("toyota_adas")
    self.t = 0
    self.messages = {}
    self.publisher = SimpleNamespace(pm=SimpleNamespace(send=self.messages.__setitem__),
                                     sm=SimpleNamespace(frame=1, all_checks=lambda services: True),
                                     last_actuators_output=structs.CarControl.Actuators(),
                                     can_rcv_cum_timeout_counter=0, rk=SimpleNamespace(remaining=0.))
    for _ in range(25):
      self.frame()

  def frame(self, status=1, pre=0, count=138, drop=False):
    self.t += 50_000_000
    packets = [self.packer.make_can_msg("STATUS_MSG", 1, {
      "RADAR_STATUS": status, "RADAR_PRE_FAULT": pre, "INVALID_COUNTER": count,
    })]
    for i, addr in enumerate(self.radar.RADAR_A_MSGS):
      if drop and i == 1:
        continue
      packets.append(self.packer.make_can_msg(addr, 1, {"VALID": int(i == 0), "LONG_DIST": 28 if i == 0 else 255}))
    packets.extend(self.packer.make_can_msg(addr, 1, {}) for addr in self.radar.RADAR_B_MSGS)
    rd = self.radar.update([(self.t, packets)])
    self.assertIsNotNone(rd)
    self.messages.clear()
    Car.state_publish(self.publisher, structs.CarState(canValid=True), custom.CarStateSP.new_message(), rd)
    return self.messages["radarTracks"]

  def test_prefault_alone_does_not_fault(self):
    for i in range(1826):
      msg = self.frame(pre=3, count=1359 if i < 1800 else 845)
      self.assertTrue(msg.valid)
      self.assertFalse(msg.radarTracks.errors.radarUnavailableTemporary)
      self.assertFalse(msg.radarTracks.errors.canError)
      self.assertEqual(len(msg.radarTracks.points), 1)
    recovered = self.frame()
    self.assertTrue(recovered.valid)
    self.assertFalse(recovered.radarTracks.errors.radarUnavailableTemporary)
    self.assertEqual(len(recovered.radarTracks.points), 1)

  def test_bad_status_and_missing_can_remain_distinct(self):
    for status in (0, 3):
      self.assertTrue(self.frame(status=status).radarTracks.errors.radarUnavailableTemporary)
    for _ in range(40):
      msg = self.frame(drop=True)
    self.assertFalse(msg.valid)
    self.assertTrue(msg.radarTracks.errors.canError)
    for _ in range(25):
      msg = self.frame()
    self.assertTrue(msg.valid)
    self.assertFalse(msg.radarTracks.errors.canError)
