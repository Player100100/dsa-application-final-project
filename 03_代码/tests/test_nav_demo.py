"""nav_demo 的目标换算测试：``--goal`` 是相对起始位姿的偏移。"""

import math
import unittest
from types import SimpleNamespace

from ds.astar import astar
from ds.mapping import ScanMapper
from demo.nav_demo import (
    choose_turn_sign,
    effective_map_radius,
    made_progress,
    map_side_for_radius,
    resolve_goal,
    side_ranges,
)


class ResolveGoalTests(unittest.TestCase):
    def test_offset_is_relative_to_start_pose(self):
        # 车头 yaw=2.754，前进 1.5 m 应落在车头方向上，而不是 odom +x。
        start = SimpleNamespace(x=-2.989, y=24.662, yaw=2.754)
        goal_x, goal_y = resolve_goal(start, (1.5, 0.0))
        self.assertAlmostEqual(goal_x, -4.377732, places=6)
        self.assertAlmostEqual(goal_y, 25.228941, places=6)

    def test_goal_uses_body_frame(self):
        # 车头朝 odom +y（yaw=π/2）：前进 1 m → (0,1)，左移 1 m → (-1,0)。
        start = SimpleNamespace(x=0.0, y=0.0, yaw=math.pi / 2)
        forward = resolve_goal(start, (1.0, 0.0))
        left = resolve_goal(start, (0.0, 1.0))
        self.assertAlmostEqual(forward[0], 0.0, places=6)
        self.assertAlmostEqual(forward[1], 1.0, places=6)
        self.assertAlmostEqual(left[0], -1.0, places=6)
        self.assertAlmostEqual(left[1], 0.0, places=6)

    def test_zero_offset_stays_at_start(self):
        start = SimpleNamespace(x=3.0, y=-4.0, yaw=1.2)
        self.assertEqual(resolve_goal(start, (0.0, 0.0)), (3.0, -4.0))


def window_grid(radius: float, center=(-2.989, 24.662)):
    side = map_side_for_radius(radius, 0.05)
    return ScanMapper(
        center=center, width_m=side, height_m=side, resolution=0.05
    ).grid


class ProgressTests(unittest.TestCase):
    def test_position_change_counts(self):
        pose = SimpleNamespace(x=0.05, y=0.0, yaw=0.0)
        self.assertTrue(made_progress(pose, (0.0, 0.0), 0.0))

    def test_rotation_in_place_counts(self):
        # 原地转向也是脱困动作，不能被判定成卡死。
        pose = SimpleNamespace(x=0.0, y=0.0, yaw=0.2)
        self.assertTrue(made_progress(pose, (0.0, 0.0), 0.0))

    def test_no_motion_is_not_progress(self):
        pose = SimpleNamespace(x=0.01, y=0.0, yaw=0.05)
        self.assertFalse(made_progress(pose, (0.0, 0.0), 0.0))

    def test_yaw_near_pi_wraps(self):
        # 从 +3.10 转到 -3.04，实际只转了约 0.14 rad，应算作有进展。
        pose = SimpleNamespace(x=0.0, y=0.0, yaw=-3.04)
        self.assertTrue(made_progress(pose, (0.0, 0.0), 3.10))


class SideRangeTests(unittest.TestCase):
    def test_missing_scan_frame_is_safe(self):
        # 实车 /scan 只有 7.4 Hz，控制循环 10 Hz：约 1/4 的拍没有新帧。
        self.assertEqual(side_ranges(None, 3.1416), (math.inf, math.inf))


class TurnSignTests(unittest.TestCase):
    def test_keeps_current_side_when_similar(self):
        # 两侧接近时保持原方向，避免对称环境下来回翻。
        self.assertEqual(choose_turn_sign(1.0, 1.0, 0.9), 1.0)
        self.assertEqual(choose_turn_sign(-1.0, 0.9, 1.0), -1.0)

    def test_switches_to_clearly_wider_side(self):
        self.assertEqual(choose_turn_sign(1.0, 0.5, 1.0), -1.0)
        self.assertEqual(choose_turn_sign(-1.0, 1.0, 0.5), 1.0)

    def test_keeps_direction_when_both_sides_open(self):
        self.assertEqual(choose_turn_sign(1.0, math.inf, math.inf), 1.0)


class EffectiveRadiusTests(unittest.TestCase):
    def test_short_goal_keeps_requested_radius(self):
        self.assertEqual(effective_map_radius(5.0, (1.5, 0.0)), 5.0)

    def test_ten_meter_goal_expands_window(self):
        self.assertAlmostEqual(effective_map_radius(5.0, (10.0, 0.0)), 10.5)

    def test_diagonal_goal_uses_distance(self):
        self.assertAlmostEqual(effective_map_radius(5.0, (3.0, 4.0)), 5.5)


class MapWindowTests(unittest.TestCase):
    def test_window_follows_nonorigin_start(self):
        # 回归：固定以 (0,0) 为中心时，真车起点 y≈24.7 m 会越界，A* 永远无解。
        start = (-2.989, 24.662)
        grid = window_grid(5.0, center=start)
        start_cell = grid.world_to_cell(*start)
        goal_cell = grid.world_to_cell(-1.489, 24.662)
        self.assertTrue(grid.in_bounds(*start_cell))
        self.assertTrue(grid.in_bounds(*goal_cell))
        self.assertTrue(astar(grid, start_cell, goal_cell).found)

    def test_default_radius_fits_five_meter_goal(self):
        # 默认 ±5 m 窗口必须容得下偏移正好 5 m 的目标（多留一格）。
        start = (-2.989, 24.662)
        grid = window_grid(5.0, center=start)
        goal_cell = grid.world_to_cell(start[0] + 5.0, start[1])
        self.assertTrue(grid.in_bounds(*goal_cell))

    def test_goal_beyond_radius_is_rejected(self):
        grid = window_grid(5.0)
        goal_cell = grid.world_to_cell(-2.989 + 5.5, 24.662)
        self.assertFalse(grid.in_bounds(*goal_cell))


if __name__ == "__main__":
    unittest.main()
