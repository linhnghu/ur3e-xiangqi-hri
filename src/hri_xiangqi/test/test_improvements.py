"""Tests for audit improvements: engine persistence, fallback, NLP, vision, and blended arm control."""

import asyncio
import json
import sys
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import numpy as np
import pytest

from hri_face_voice.face import ExpressionClassifier, select_primary_face
from hri_live_voice.gemini_key import load_gemini_key
from hri_ur3e_sim.arm import SimArm
from hri_ur3e_sim.layout import (
    CLEAR,
    HEIGHT,
    JOINTS,
    PARK,
    SITES,
    SURFACE,
    TILES,
    TOUCH,
    joints,
    trajectory_profile,
)
from hri_ur3e_sim.model import make_meshes
from hri_ur3e_sim.vision import (
    BoardVision,
    default_projection,
    fit_homography,
    infer_red_move,
)
from hri_xiangqi.adaptation import INITIAL_ELO, load_profile, save_profile
from hri_xiangqi.coach import (
    board_context,
    explain_illegal,
    opening_name,
    player_appraisal,
    story_summary,
)
from hri_xiangqi.dialogue import introduction, offline_small_talk
from hri_xiangqi.game import _ENGINE, Game, evaluate, position_command
from hri_xiangqi.match import Match
from hri_xiangqi.speech import classify


def test_history_aware_position_command_and_persistent_engine_reuse():
    g = Game()
    assert position_command(g.fen) == f'position fen {g.fen}'
    g.commit(g.plan('H3E3'))
    g.commit(g.plan('B10C8'))
    cmd = position_command(g.fen)
    assert cmd.endswith('moves h3e3 b10c8')

    scores_1 = evaluate(g.fen, g.legal[:4], 1400)
    pid_1 = _ENGINE._proc.pid
    assert pid_1 > 0 and len(scores_1) == 4

    scores_2 = evaluate(g.fen, g.legal[:4], 1400)
    assert _ENGINE._proc.pid == pid_1 and len(scores_2) == 4

    # Simulate unexpected engine crash and confirm transparent recovery.
    _ENGINE._proc.kill()
    _ENGINE._proc.wait(timeout=1)
    scores_3 = evaluate(g.fen, g.legal[:3], 1200)
    assert _ENGINE._proc.pid != pid_1 and len(scores_3) == 3


def test_live_controller_single_option_fast_path():
    scripts_dir = str(Path(__file__).resolve().parents[2] / 'hri_live_voice/scripts')
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    pytest.importorskip('google.genai')
    import live_controller

    api = Mock()
    chosen = asyncio.run(
        live_controller.select_move(
            api,
            'gemini-4-live',
            {'variant': 'xiangqi', 'options': [{'id': 1, 'move': 'B10C8'}]},
        )
    )
    assert chosen == 1
    api.live.connect.assert_not_called()


def test_gemini_live_fallback_keeps_game_moving_on_disconnect_or_double_timeout():
    m = Match()
    m.pool.submit = lambda fn, fen, legal, level: _immediate(
        [(mv, -10 * i) for i, mv in enumerate(legal)] if fn is evaluate else list(legal[:2])
    )
    try:
        # Case 1: Live is completely disconnected -> falls back immediately to local analysis.
        m.hear('Pháo 2 bình 5')
        m.tick()
        assert len(m.game.history) == 2
        assert m.provider == 'local_fallback'

        # Case 2: Live is connected, times out twice while board is unchanged -> falls back cleanly.
        m.hear('Hoàn tác')
        m.live.ready = True
        m.live.send = Mock(return_value=True)
        m.hear('E4E5')
        m.tick()
        m.choice.set_exception(TimeoutError('slow 1'))
        m.tick()
        assert m.retried and m.choice is not None
        m.choice.set_exception(TimeoutError('slow 2'))
        m.tick()
        assert not m.failed and len(m.game.history) == 2
        assert m.provider == 'local_fallback'
    finally:
        m.close()


def _immediate(value):
    fut = Future()
    fut.set_result(value)
    return fut


def test_multi_face_selection_and_focused_gaze_sad_guard():
    # Primary player near center (110x110), spectator standing behind in corner (45x45).
    player = np.array([105, 95, 110, 110] + [0] * 11, dtype=np.float32)
    spectator = np.array([10, 15, 45, 45] + [0] * 11, dtype=np.float32)
    tiny_noise = np.array([150, 150, 15, 15] + [0] * 11, dtype=np.float32)
    faces = np.vstack([spectator, player, tiny_noise])
    chosen = select_primary_face(faces, 320, 240)
    assert chosen is not None and float(chosen[2]) == 110.0

    clf = ExpressionClassifier.__new__(ExpressionClassifier)
    clf.min_confidence = 0.45
    # Focused chess face where sad (0.49) barely edges out neutral (0.45) -> neutral.
    probs_focused = np.array([0.01, 0.01, 0.01, 0.02, 0.45, 0.49, 0.01], dtype=np.float32)
    assert clf.classify_probabilities(probs_focused) == 'binh_thuong'
    # Genuine sad expression -> sad.
    probs_sad = np.array([0.02, 0.01, 0.02, 0.02, 0.18, 0.73, 0.02], dtype=np.float32)
    assert clf.classify_probabilities(probs_sad) == 'buon'


def test_profile_persistence_across_games_and_sessions(tmp_path):
    profile = tmp_path / 'profile.json'
    assert load_profile(profile)['player_elo'] == INITIAL_ELO

    m1 = Match(offline=True, profile_path=profile)
    m1.pool.submit = lambda fn, fen, legal, level: _immediate(
        [('H3E3', 80), ('B3E3', 75), ('I1I2', -220)] if fn is evaluate else [legal[0]]
    )
    try:
        m1.hear('Mình tên Linh')
        m1.play('H3E3')
        m1.tick()
        earned = m1.context['player_elo']
        assert earned > INITIAL_ELO
        m1.hear('Đầu hàng')
        m1.hear('Ván mới')
        # Earned Elo carries over into the new game when profile persistence is enabled.
        assert m1.context['player_elo'] == earned
    finally:
        m1.close()

    # Reloading in a brand-new Match session restores name and rating.
    m2 = Match(offline=True, profile_path=profile)
    try:
        assert m2.dialogue.name == 'Linh'
        assert m2.context['player_elo'] == earned
    finally:
        m2.close()
    save_profile(profile, player_elo=9999, rated_moves=-3, name='  Minh  ', solved=4)
    reloaded = load_profile(profile)
    assert reloaded == {'name': 'Minh', 'player_elo': 2600, 'rated_moves': 0, 'solved': 4}


@pytest.mark.parametrize(
    ('utterance', 'expected'),
    [
        ('tuong 3 tien 5', 'G1E3'),
        ('tuong 5 tien 1', 'E1E2'),
        ('tuong G1 sang E3', 'G1E3'),
        ('tuong E1 sang E2', 'E1E2'),
        ('Chuyển tốt từ E tư sang E năm', 'E4E5'),
        ('tu e tu sang e5', 'E4E5'),
        ('E tư tiến E năm', 'E4E5'),
        ('Chuyển xe từ A1 sang A2', 'A1A2'),
    ],
)
def test_vietnamese_unaccented_tuong_and_rank_four_parsing(utterance, expected):
    assert classify(utterance, Game()) == ('move', expected)


def test_tandem_front_rear_traditional_notation():
    with patch('hri_xiangqi.game.INITIAL', '4k4/9/9/9/4P4/9/9/7R1/9/4K2R1 w - - 0 1'):
        g = Game()
        for phrase in ('Tiền Xe bình 5', 'Xe trước bình 5', 'tiền xe 2 bình 5'):
            assert classify(phrase, g) == ('move', 'H3E3')
        for phrase in ('Hậu Xe tiến 1', 'Xe sau tiến 1', 'xe sau tien 1'):
            assert classify(phrase, g) == ('move', 'H1H2')


def test_gemini_key_env_fallback(monkeypatch):
    monkeypatch.setattr('hri_live_voice.gemini_key._store', Mock(side_effect=RuntimeError('no dbus')))
    monkeypatch.setenv('GEMINI_API_KEY', 'AIzaSyDummyTestKey123')
    assert load_gemini_key() == 'AIzaSyDummyTestKey123'


def test_blended_quintic_trajectory_profile_and_calibrated_dh():
    start_nom = joints(*PARK)
    drifted = tuple(q + 0.015 for q in start_nom)
    waypoints = [PARK, (*SITES['H3'], CLEAR), (*SITES['E3'], CLEAR), (*SITES['E3'], TOUCH)]
    prof = trajectory_profile(waypoints, 1.25, start_joints=drifted)
    assert len(prof) > 20
    q0, v0, a0, t0 = prof[0]
    qf, vf, af, tf = prof[-1]
    assert t0 == 0.0 and tf > 0.2
    assert q0 == pytest.approx(drifted)
    assert qf == pytest.approx(joints(*SITES['E3'], TOUCH))
    assert v0 == (0.0,) * 6 and vf == (0.0,) * 6
    assert a0 == (0.0,) * 6 and af == (0.0,) * 6
    assert max(abs(x) for _, vel, _, _ in prof for x in vel) < 2.71

    custom_q = joints(*PARK, dh={'tool': 0.125})
    assert custom_q != start_nom
    with pytest.raises(ValueError):
        joints(0.05, 0.0, CLEAR)


def test_cjk_mesh_generation_works_with_fallback_font(tmp_path):
    with patch('hri_ur3e_sim.model.FALLBACK_FONTS', (('/nonexistent/font.ttc', 0),)):
        make_meshes(tmp_path)
    assert (tmp_path / 'R.stl').stat().st_size > 84


def test_sim_arm_joint_feedback_grasp_retry_and_recovery(monkeypatch):
    monkeypatch.setenv('ROS_LOCALHOST_ONLY', '1')
    monkeypatch.delenv('ROS_DISCOVERY_SERVER', raising=False)

    node = MagicMock()
    action_client = MagicMock()
    action_client.server_is_ready.return_value = True

    with patch('rclpy.action.ActionClient', return_value=action_client):
        arm = SimArm(node, 1.25)

    arm.valve.get_subscription_count.return_value = 1
    positions = {k: k for k in TILES}
    arm.observe_joints(SimpleNamespace(name=JOINTS, position=list(joints(*PARK))))
    assert arm.actual_joints == pytest.approx(joints(*PARK))

    # Simulate transient error and verify recover() restores readiness when board is intact.
    scene = {
        't': 1.0,
        'held': '',
        'ack': '',
        'tip': list(PARK),
        'pieces': {k: [*SITES[k], SURFACE + HEIGHT / 2, 1.0] for k in TILES},
    }
    arm.scene = scene
    arm.seen = 1e12
    arm.error = 'Lỗi tạm thời'
    with patch('hri_ur3e_sim.arm.monotonic', return_value=1e12):
        assert arm.recover(positions)
        assert arm.error is None and arm.ready(positions)


def test_overhead_board_vision_occupancy_move_detection_and_homography():
    vision = BoardVision()
    proj = default_projection()
    assert len(proj) == 122  # All 90 intersections + 32 rack slots fit inside 480x640!

    def render_frame(positions, *, arm_occluding=False):
        img = np.full((640, 480, 3), (232, 186, 120), dtype=np.uint8)
        for tile, loc in positions.items():
            if loc.startswith('@'):
                continue
            u, v, r = proj[loc]
            yy, xx = np.ogrid[:640, :480]
            mask = (xx - u) ** 2 + (yy - v) ** 2 <= r**2
            ring = ((xx - u) ** 2 + (yy - v) ** 2 <= (0.7 * r) ** 2) & (
                (xx - u) ** 2 + (yy - v) ** 2 >= (0.35 * r) ** 2
            )
            img[mask] = (255, 241, 202)
            img[ring] = (178, 35, 35) if TILES[tile].isupper() else (29, 50, 64)
        if arm_occluding:
            u, v, r = proj['E5']
            img[v - r : v + r, u - r : u + r] = (32, 199, 191)  # JADE suction ring
        return img

    g = Game()
    snap0 = vision.analyze_rgb(render_frame(g.positions))
    assert not snap0.occluded and snap0.red_count == 16 and snap0.black_count == 16
    assert vision.matches_board(g.positions)

    occluded_snap = vision.analyze_rgb(render_frame(g.positions, arm_occluding=True))
    assert occluded_snap.occluded and not vision.matches_board(g.positions)

    g.commit(g.plan('H3E3'))
    snap1 = vision.analyze_rgb(render_frame(g.positions))
    assert vision.matches_board(g.positions)
    assert infer_red_move(snap0.cells, snap1.cells) == 'H3E3'

    corners_xy = [SITES['A1'], SITES['I1'], SITES['I10'], SITES['A10']]
    corners_uv = [(proj[c][0], proj[c][1]) for c in ('A1', 'I1', 'I10', 'A10')]
    h_mat = fit_homography(corners_xy, corners_uv)
    calibrated = BoardVision(homography=h_mat)
    calibrated.analyze_rgb(render_frame(g.positions))
    assert calibrated.matches_board(g.positions)


def test_natural_introduction_variants_and_false_positive_guards():
    assert introduction('Chào Mây, mình tên là Minh Anh') == 'Minh Anh'
    assert introduction('Mình là Hoàng Nam') == 'Hoàng Nam'
    assert introduction('Mình tên Nam, mới tập chơi.') == 'Nam'
    assert introduction('Xin chào Mây, gọi mình là Bảo Châu nhé!') == 'Bảo Châu'
    assert introduction('Mình đang buồn') is None
    assert introduction('Mình là người mới tập chơi') is None


def test_natural_commands_invitations_and_offline_small_talk():
    g = Game()
    assert classify('Đi nhầm rồi', g) == ('undo', None)
    assert classify('Cho mình đi lại', g) == ('undo', None)
    assert classify('Bí quá', g) == ('hint', None)
    assert classify('Đi nước nào bây giờ', g) == ('hint', None)
    assert offline_small_talk('Cảm ơn Mây nha')
    assert offline_small_talk('Khó quá', 'Nam')
    assert offline_small_talk('Xin chào', 'Minh Anh').startswith('Chào Minh Anh!')

    m = Match(offline=True)
    m.pool.submit = lambda fn, fen, legal, level: _immediate(list(legal))
    try:
        m.hear('Chào Mây!')
        assert 'Chế độ cục bộ' not in m.dialogue.lines[-1][1]
        m.started = m.last_conversation = monotonic() - 60
        m.tick()
        m.partner.note = replace(m.partner.note, when=monotonic() - 1)
        m.tick()
        m.hear('Chưa cần đâu')
        assert not m.hint and not m.busy
        m.dialogue.invitation = (m.command_version(), monotonic(), 'hint')
        m.hear('Ừm')
        m.tick()
        assert m.hint is not None
    finally:
        m.close()


def test_board_context_in_live_board_and_react_vs_announce():
    m = Match(audio=True)
    m.live.ready = True
    m.live.audio = m.live.sound = True
    m.live.send = Mock(return_value=True)
    try:
        ctx = board_context(m.game)
        assert ctx['phase'] == 'khai cuộc'
        packet = m.live.board()
        assert packet['phase'] == 'khai cuộc' and packet['balance'] == ctx['balance']
        assert len(json.dumps(packet, ensure_ascii=False).encode()) < 3900

        # Spontaneously generated comments use react() so Gemini phrases them naturally.
        m.comment('Mình lấy Tốt ở C4 bằng Pháo nhé.')
        m.partner.note = replace(m.partner.note, when=monotonic() - 1)
        m.tick()
        assert m.live.send.call_args.args[0] == 'react'

        # Exact text shown on screen (say) uses announce('recall').
        m.live.reset_turn()
        m.say('Mình đi rồi nhé.')
        m.partner.note = replace(m.partner.note, when=monotonic() - 1)
        m.tick()
        assert m.live.send.call_args.args[0] == 'recall'

        # Hint invitations also keep exact wording via announce('recall').
        m.live.reset_turn()
        m.comment('Mình gợi ý một nước nhé?', invitation='hint')
        m.partner.note = replace(m.partner.note, when=monotonic() - 1)
        m.tick()
        assert m.live.send.call_args.args[0] == 'recall'
    finally:
        m.close()


def _fen_game(fen):
    """Build a Game whose materialized board/positions match a custom Xiangqi FEN."""
    from hri_ur3e_sim.layout import FILES
    from hri_xiangqi.game import VARIANT, rules

    g = Game()
    g.fen = fen
    g.red = fen.split()[1] == 'w'
    g.legal = tuple(m.upper() for m in rules.legal_moves(VARIANT, fen, []))
    g.check = rules.gives_check(VARIANT, fen, [])
    board = {}
    for rank, row in zip(range(10, 0, -1), fen.split()[0].split('/')):
        col = 0
        for ch in row:
            if ch.isdigit():
                col += int(ch)
            else:
                board[f'{FILES[col]}{rank}'] = ch
                col += 1
    g.board = board
    g.at = {cell: cell for cell in board}
    return g


def test_hri_opening_story_and_empathic_appraisal():
    g = Game()
    assert opening_name(g) == '' and story_summary(g) == ''
    g.commit(g.plan('H3E3'))
    assert opening_name(g) == 'Pháo đầu'
    assert 'Pháo đầu' in story_summary(g)
    # Turn 1 (len=1) stays silent so it doesn't overlap opening reaction.
    assert player_appraisal(g, None, 'binh_thuong') is None

    g.commit(g.plan('H10G8'))
    g.commit(g.plan('B3B10'))  # Red captures Black Knight (major piece) on turn 3
    assert 'đổi quân mạnh 1-0' in story_summary(g)
    app_cap = player_appraisal(g, None, 'binh_thuong')
    assert app_cap and 'Mã' in app_cap and 'B10' in app_cap

    # Brilliant move praise (no Elo/cp leak)
    g.commit(g.plan('A10B10'))
    g.commit(g.plan('H1G3'))
    good = {'excluded': '', 'loss_cp': 0, 'challenge_elo': 1550, 'mate_swing': False}
    app_good = player_appraisal(g, good, 'vui', role='coach')
    assert app_good and 'Elo' not in app_good and 'cp' not in app_good.lower()

    # Blunder with sad mood -> gentle encouragement, no Elo/cp leak
    blunder = {'excluded': '', 'loss_cp': 320, 'challenge_elo': 1200, 'mate_swing': False}
    app_sad = player_appraisal(g, blunder, 'buon', role='friend')
    assert app_sad and 'mạo hiểm' in app_sad and 'Elo' not in app_sad

    # Check reaction
    gc = _fen_game('4k4/9/9/9/9/9/9/9/4R4/4K4 b - - 0 1')
    gc.turns = [SimpleNamespace(move='E1E2', red=True, steps=(object(),))] * 3
    assert gc.check
    assert 'chiếu' in player_appraisal(gc, None, 'binh_thuong').lower()

    # Verify story & role fit safely inside Live board JSON budget (<3900 bytes).
    m = Match(audio=True)
    try:
        m.game = g
        pkt = m.live.board()
        assert pkt['role'] == 'friend' and 'Pháo đầu' in pkt['story']
        assert len(json.dumps(pkt, ensure_ascii=False).encode()) < 3900
    finally:
        m.close()


def test_hri_trust_repair_explain_illegal():
    g = Game()
    assert 'trống' in explain_illegal(g, 'E5E6')
    assert 'quân Đen' in explain_illegal(g, 'E10E9')
    assert 'quân Đỏ' in explain_illegal(g, 'A1B1')
    assert 'chưa qua sông' in explain_illegal(g, 'E4D4')
    assert 'ngòi' in explain_illegal(g, 'H3H8') or 'quân Đỏ' in explain_illegal(g, 'H3H8')
    # Cannon capture with 0 screens (move H3 -> H7 where H7 has black pawn)
    gc = _fen_game('3k5/9/9/7p1/9/9/9/7C1/9/4K4 w - - 0 1')
    assert 'ngòi' in explain_illegal(gc, 'H3H7')
    # Knight blocked leg (move H1 -> G3 when H2 is occupied)
    gnb = _fen_game('3k5/9/9/9/9/9/9/9/7P1/4K2N1 w - - 0 1')
    assert 'cản chân' in explain_illegal(gnb, 'H1G3')
    # Elephant across river
    gb = _fen_game('3k5/9/9/9/9/9/4B4/9/9/4K4 w - - 0 1')
    assert 'qua sông' in explain_illegal(gb, 'E4C6')
    # Facing check / in check
    gk = _fen_game('4k4/9/9/9/9/9/9/4r4/9/4K3R w - - 0 1')
    assert 'chiếu' in explain_illegal(gk, 'I1I2')
    assert 'chưa hợp lệ' in explain_illegal(g, None)


def test_hri_social_roles_adaptive_pacing_and_episodic_memory(tmp_path):
    g = Game()
    assert classify('Làm huấn luyện viên nhé', g) == ('role', 'coach')
    assert classify('Làm thầy đi', g) == ('role', 'coach')
    assert classify('Chơi kịch tính đi', g) == ('role', 'rival')
    assert classify('Nói chuyện bình thường thôi', g) == ('role', 'friend')

    profile = tmp_path / 'profile.json'
    m = Match(offline=True, profile_path=profile)
    m.pool.submit = lambda fn, fen, legal, level: _immediate(
        [('H3E3', 80), ('B3E3', 75), ('I1I2', -220)] if fn is evaluate else [legal[0]]
    )
    try:
        assert m.role == 'friend'
        assert m.nudge_delay() == 55.0
        m.think_times.extend([5.0, 6.0])
        assert m.nudge_delay() == 30.0
        m.think_times.clear()
        m.think_times.extend([40.0, 45.0])
        assert m.nudge_delay() == 75.0

        m.hear('Làm huấn luyện viên nhé')
        assert m.role == 'coach' and 'hướng dẫn' in m.tone()
        m.hear('Chơi kịch tính đi')
        assert m.role == 'rival' and 'đối thủ' in m.tone()

        m.hear('Mình tên Minh')
        m.play('H3E3')
        m.tick()
        assert m.last_opening == 'Pháo đầu'
        m.hear('Đầu hàng')
        assert m.profile_games == 1 and m.profile_losses == 1
    finally:
        m.close()

    # Reopen session: episodic memory greets player referencing previous opening.
    m2 = Match(offline=True, profile_path=profile)
    try:
        first_msg = m2.dialogue.lines[0][1]
        assert 'Minh' in first_msg and 'Pháo đầu' in first_msg
        saved = load_profile(profile)
        assert saved['last_opening'] == 'Pháo đầu' and saved['games_played'] == 1
        assert saved['losses'] == 1 and saved['wins'] == 0
    finally:
        m2.close()


def test_visual_baseline_calibration_7class_and_head_pose():
    from hri_face_voice.face import (
        AWAY,
        BaselineCalibrator,
        ExpressionClassifier,
        head_pose_engaged,
    )

    # Neutral resting face slightly skewed toward sad (~0.40 sad, ~0.48 neutral).
    resting = np.array([0.02, 0.01, 0.01, 0.06, 0.48, 0.40, 0.02], dtype=np.float64)
    cal = BaselineCalibrator(target_frames=18)
    for _ in range(18):
        assert not cal.ready
        cal.observe(resting)
    assert cal.ready and cal.sad_bias > 0.15

    # Borderline sad resting frame should calibrate back to neutral.
    borderline = np.array([0.02, 0.01, 0.01, 0.02, 0.40, 0.52, 0.02], dtype=np.float64)
    clf = ExpressionClassifier.__new__(ExpressionClassifier)
    clf.min_confidence = 0.45
    clf.baseline = cal
    assert clf.classify_probabilities(borderline) == 'binh_thuong'

    # Genuine strong sadness stays 'buon'.
    genuine_sad = np.array([0.02, 0.01, 0.01, 0.01, 0.12, 0.82, 0.01], dtype=np.float64)
    assert clf.classify_probabilities(genuine_sad) == 'buon'

    # Uncalibrated classifier maps angry (0) -> cang_thang, surprise (6) -> ngac_nhien,
    # and guards borderline brow furrow near neutral.
    raw_clf = ExpressionClassifier.__new__(ExpressionClassifier)
    raw_clf.min_confidence = 0.45
    angry = np.array([0.70, 0.02, 0.02, 0.02, 0.20, 0.02, 0.02], dtype=np.float64)
    surprise = np.array([0.02, 0.02, 0.02, 0.06, 0.20, 0.02, 0.66], dtype=np.float64)
    furrow = np.array([0.46, 0.02, 0.02, 0.02, 0.40, 0.04, 0.04], dtype=np.float64)
    assert raw_clf.classify_probabilities(angry) == 'cang_thang'
    assert raw_clf.classify_probabilities(surprise) == 'ngac_nhien'
    assert raw_clf.classify_probabilities(furrow) == 'binh_thuong'

    # Head pose yaw check from YuNet 5 landmarks: [x,y,w,h, rx,ry, lx,ly, nx,ny, ...]
    facing = np.array([100, 80, 100, 100, 130, 110, 170, 110, 150, 130], dtype=np.float32)
    turned = np.array([100, 80, 100, 100, 130, 110, 170, 110, 185, 130], dtype=np.float32)
    tiny_eyes = np.array([0, 0, 10, 10, 5, 5, 6, 5, 9, 7], dtype=np.float32)
    assert head_pose_engaged(facing)
    assert not head_pose_engaged(turned)
    assert head_pose_engaged(tiny_eyes)
    assert AWAY == 'mat_tap_trung'


def test_prosody_tracker_calibration_and_energy_scoring():
    from hri_live_voice.playback import ProsodyTracker

    def make_tone(amp, freq_hz=220, n_samples=640):
        t = np.arange(n_samples, dtype=np.float32) / 16000.0
        sig = amp * np.sin(2.0 * np.pi * freq_hz * t)
        return np.clip(sig, -32768, 32767).astype('<i2').tobytes()

    silence = bytes(1280)
    tracker = ProsodyTracker()

    # Pure silence emits nothing.
    for _ in range(25):
        assert tracker.feed(silence) is None

    def feed_utterance(amp, freq_hz, speech_frames, pause_every=0):
        out = None
        for i in range(speech_frames):
            # Vary amplitude slightly to mimic natural speech envelope.
            mod = amp * (0.75 if pause_every and i % pause_every == 0 else 1.0)
            frame = silence if (pause_every and i % pause_every == 0) else make_tone(mod, freq_hz)
            out = tracker.feed(frame) or out
        for _ in range(ProsodyTracker.END_SILENCE_FRAMES):
            out = tracker.feed(silence) or out
        return out

    # First two utterances warm up baseline.
    u1 = feed_utterance(1800, 220, 15)
    u2 = feed_utterance(1900, 220, 15)
    assert u1 is not None and not u1['calibrated']
    assert u2 is not None and not u2['calibrated']

    # Energy is an arousal cue, independent of positive or negative sentiment.
    excited = feed_utterance(4200, 380, 20)
    assert excited is not None and excited['calibrated']
    assert excited['score'] >= 65 and excited['tag'] == 'nang_luong_cao'

    # Quiet, lower, hesitant speech -> low score ('tram').
    quiet = feed_utterance(750, 130, 22, pause_every=2)
    assert quiet is not None and quiet['calibrated']
    assert quiet['score'] <= 35 and quiet['tag'] == 'tram'


def test_speech_sentiment_and_extended_mood_report():
    from hri_xiangqi.adaptation import speech_sentiment
    from hri_xiangqi.speech import mood_report

    pos = speech_sentiment('Haha nước đó hay quá Mây ơi!')
    assert pos is not None and pos[0] > 70 and pos[1] == 'hao_hung'
    neg = speech_sentiment('Trời ơi bí quá, toang rồi!')
    assert neg is not None and neg[0] < 30 and neg[1] == 'cang_thang'
    tired = speech_sentiment('Mình hơi mệt rồi, mỏi mắt quá')
    assert tired is not None and tired[1] == 'met'
    bored = speech_sentiment('Ván này dễ quá, chán quá đi')
    assert bored is not None and bored[1] == 'chan'
    assert speech_sentiment('Pháo 2 bình 5') is None
    assert speech_sentiment('Bạn có vui không?') is None

    assert mood_report('Mình đang mệt quá') == 'met'
    assert mood_report('Mây ơi, mình hơi căng thẳng') == 'cang_thang'
    assert mood_report('Tôi đang chán') == 'chan'


def test_multimodal_fusion_renormalization_and_contextual_thinking_time():
    from hri_xiangqi.adaptation import MoodWindow, adapt

    # Speech-only when camera has no signal -> renormalized weight 1.0.
    w_speech = MoodWindow()
    w_speech.add_speech(88, 48, 'hao_hung')
    obs_s = w_speech.observe(50, 0)
    assert obs_s['emotion_source'] == 'speech'
    assert obs_s['emotion_score'] == 88
    assert obs_s['channels']['speech']['weight'] == 1.0
    assert obs_s['channels']['visual']['weight'] == 0.0
    assert obs_s['affect_state'] == 'flow'

    # All 4 channels active -> weights sum to ~1.0 and source is 'multimodal'.
    w_all = MoodWindow()
    for i in range(15):
        w_all.add('vui', 50 - (14 - i) * 0.5)
    w_all.add_speech(85, 48, 'hao_hung')
    w_all.add_prosody(78, 49, 'hao_hung')
    w_all.add_behavior('brilliant', 45)
    obs_all = w_all.observe(50, 12, baseline_think=10.0)
    assert obs_all['emotion_source'] == 'multimodal'
    total_w = sum(ch['weight'] for ch in obs_all['channels'].values())
    assert total_w == pytest.approx(1.0, abs=0.01)
    assert obs_all['affect_state'] == 'flow' and obs_all['emotion_score'] >= 75

    # Contextual thinking time: slow + strong/complex move = Flow (no penalty).
    w_flow = MoodWindow()
    obs_flow = w_flow.observe(
        50,
        30,
        baseline_think=15.0,
        last_grade={'excluded': '', 'loss_cp': 10, 'challenge_elo': 1550, 'mate_swing': False},
    )
    assert obs_flow['channels']['pacing']['active']
    assert obs_flow['channels']['pacing']['score'] >= 65
    assert obs_flow['affect_state'] == 'flow'

    # Slow + blunder/hint = Frustrated.
    w_frust = MoodWindow()
    w_frust.add_behavior('hint', 45)
    obs_frust = w_frust.observe(
        50,
        32,
        baseline_think=15.0,
        last_grade={'excluded': '', 'loss_cp': 260, 'challenge_elo': 1200, 'mate_swing': False},
    )
    assert obs_frust['channels']['pacing']['score'] <= 30
    assert obs_frust['affect_state'] == 'frustrated'

    # Fast + blunder = Bored -> adapt() nudges +100 when score is neutral.
    w_bored = MoodWindow()
    w_bored.add_behavior('fast_blunder', 45)
    obs_bored = w_bored.observe(50, 3, baseline_think=12.0)
    assert obs_bored['affect_state'] == 'bored'
    neutral_bored = {**obs_bored, 'emotion_score': 50, 'expression_hint': 'binh_thuong'}
    assert adapt(neutral_bored, None, 'auto')['emotion_delta'] == 100

    # Tired with low score eases by at least -120.
    tired_obs = {
        **obs_bored,
        'emotion_score': 42,
        'expression_hint': 'binh_thuong',
        'affect_state': 'tired',
        'emotion_source': 'speech',
    }
    assert adapt(tired_obs, None, 'auto')['emotion_delta'] == -120


def test_match_flow_adaptation_prosody_pipe_and_debug_dicts():
    from hri_xiangqi.adaptation import MoodWindow
    from hri_xiangqi.debug import AFFECT_STATES, REASONS, SOURCES

    m = Match(offline=True)
    m.pool.submit = lambda fn, fen, legal, level: _immediate(
        [('H3E3', 80), ('B3E3', 75), ('I1I2', -220)] if fn is evaluate else [legal[0]]
    )
    try:
        # Prosody event from live pipe feeds mood window cleanly.
        m.live.event('prosody', {'score': 82, 'tag': 'hao_hung', 'calibrated': True})
        assert len(m.mood.prosody_samples) == 1

        # Explicit tired report slows nudges and adjusts tone without leaking Elo.
        m.hear('Mình đang mệt quá')
        assert m.observe()['affect_state'] == 'tired'
        assert 'đỡ mệt' in m.tone()
        assert m.nudge_delay() > 55.0

        # Conversational boredom triggers playful tone and quiz invitation when idle.
        m.report = None
        m.mood = MoodWindow()
        m.hear('Ván này dễ quá, chán quá')
        assert m.observe()['affect_state'] == 'bored'
        assert 'hóm hỉnh' in m.tone()
        m.started = m.last_conversation = monotonic() - 60
        m.tick()
        assert m.partner.note is not None and m.partner.note.invitation == 'quiz'

        # Verify zero Elo leaks in player-facing lines.
        assert not any('Elo' in line for _, line in m.dialogue.lines)

        # DebugView lookup tables cover all multimodal states and sources.
        assert 'fused' in REASONS
        for key in ('flow', 'frustrated', 'bored', 'tired', 'balanced'):
            assert key in AFFECT_STATES
        for key in ('camera', 'player', 'multimodal', 'speech', 'prosody', 'pacing', 'default'):
            assert key in SOURCES
    finally:
        m.close()


@pytest.mark.parametrize(
    ('phrase', 'expected'),
    [
        ('Mây ơi mình đầu hàng đi', 'surrender'),
        ('Mình chịu thua rồi', 'surrender'),
        ('Em xin thua ván này', 'surrender'),
        ('Thôi mình đầu hàng nhé', 'surrender'),
        ('Đầu hàng được không?', 'surrender'),
        ('Mình xin hàng', 'surrender'),
        ('Dọn bàn đi Mây', 'clean'),
        ('Dọn lại bàn cờ giúp mình được không?', 'clean'),
        ('Xếp lại quân cờ nhé', 'clean'),
        ('Thu dọn bàn cờ', 'clean'),
        ('Reset bàn cờ', 'clean'),
        ('Chơi lại từ đầu đi', 'reset'),
        ('Làm ván nữa nào', 'reset'),
        ('Đánh lại ván mới', 'reset'),
        ('Đầu hàng rồi dọn bàn đi', 'surrender_reset'),
        ('Mình đầu hàng và chơi ván mới', 'surrender_reset'),
        ('Nếu mình đầu hàng thì sao?', 'chat'),
        ('Đừng dọn bàn', 'chat'),
        ('Có nên đầu hàng không?', 'chat'),
        ('Không đầu hàng đâu', 'chat'),
        ('Dọn bàn hoặc đi tiếp?', 'chat'),
    ],
)
def test_surrender_clean_reset_natural_vietnamese_parsing(phrase, expected):
    assert classify(phrase, Game(), spoken=True)[0] == expected


def test_midgame_clean_voice_surrender_no_cut_and_epoch_tolerance():
    m = Match(audio=True)
    m.live.ready = True
    m.live.audio = m.live.sound = True
    m.live.send = Mock(return_value=True)
    m.pool.submit = lambda fn, fen, legal, level: _immediate(
        [('H3E3', 80), ('B3E3', 75)] if fn is evaluate else list(legal[:2])
    )
    try:
        # Fresh board replies politely without crashing.
        m.hear('Dọn bàn đi Mây')
        assert 'khai cuộc' in m.dialogue.lines[-1][1]

        # Mid-game clean works immediately even while choice/analysis is in flight.
        m.play('H3E3')
        m.tick()
        assert m.choice is not None
        m.hear('Dọn lại bàn cờ nhé')
        assert not m.game.turns and not m.game.result and m.choice is None

        # Voice surrender during a concurrent epoch increment executes cleanly,
        # provides say_exactly, and never queues a duplicate spoken ending note.
        m.play('H3E3')
        m.live.send.reset_mock()
        m.live.event('input', 'Mây ơi mình đầu hàng rồi.')
        preview = m.live.board()
        assert 'say_exactly' in preview and 'nhận ván' in preview['say_exactly']
        m.epoch += 1
        m.live.event('input_end')
        m.live.event('output', preview['say_exactly'])
        m.live.event('end')
        assert m.game.result == 'black' and m.score['black'] == 1
        assert m.partner.note is None
        assert not any(call.args == ('cut', True) for call in m.live.send.call_args_list)

        # Voice clean resets cleanly without sending cut to interrupt Mây's reply.
        m.live.send.reset_mock()
        m.live.event('input', 'Dọn bàn đi Mây.')
        preview_clean = m.live.board()
        assert 'say_exactly' in preview_clean
        m.epoch += 1
        m.live.event('input_end')
        m.live.event('output', preview_clean['say_exactly'])
        m.live.event('end')
        assert not m.game.result and not m.game.turns
        assert not any(call.args == ('cut', True) for call in m.live.send.call_args_list)

        # Compound surrender + reset counts the loss and resets to a fresh board.
        m.play('H3E3')
        m.hear('Đầu hàng rồi dọn bàn đi')
        assert m.score['black'] == 2 and not m.game.result and not m.game.turns
    finally:
        m.close()


@pytest.mark.parametrize(
    ('phrase', 'expected'),
    [
        ('Đánh nước đó đi', 'reference'),
        ('Đánh nước đó đi Mây', 'reference'),
        ('Mây đánh nước đó giúp mình nhé?', 'reference'),
        ('Đi nước đấy đi', 'reference'),
        ('Đi nước này luôn', 'reference'),
        ('Đánh nước Mây vừa gợi ý', 'reference'),
        ('Đánh như Mây bảo', 'reference'),
        ('Chốt nước đó', 'reference'),
        ('Thực hiện nước đó giúp mình', 'reference'),
        ('Đánh nước đó được không?', 'reference'),
        ('Nếu đánh nước đó thì sao?', 'chat'),
        ('Đừng đánh nước đó', 'chat'),
        ('Có nên đánh nước đó không?', 'chat'),
        ('Không đi nước đó đâu', 'chat'),
        ('Chốt 5 tiến 1', 'move'),
    ],
)
def test_reference_move_natural_vietnamese_parsing(phrase, expected):
    assert classify(phrase, Game(), spoken=True)[0] == expected


def test_hint_then_play_suggested_move_executes_for_all_paths():
    m = Match(audio=True)
    m.live.ready = True
    m.live.audio = m.live.sound = True
    m.live.send = Mock(return_value=True)
    m.pool.submit = lambda fn, fen, legal, level: _immediate(
        [('H3E3', 80), ('B3E3', 75)] if fn is evaluate else sorted(legal, key=lambda mv: mv != 'H3E3')
    )
    try:
        # 1. Explicit hint -> casual chat -> voice "Đánh nước đó đi Mây" actually moves H3E3
        #    without cutting off Mây's confirmation audio.
        m.hear('Gợi ý')
        m.tick()
        m.live.event('end')
        assert m.reference() == 'H3E3'
        m.hear('Cảm ơn Mây')
        m.live.event('end')
        assert m.reference() == 'H3E3'
        m.live.send.reset_mock()
        m.live.event('input', 'Đánh nước đó đi Mây.')
        preview = m.live.board()
        assert preview.get('say_exactly') == 'Từ H3 sang E3 nhé!'
        m.live.event('input_end')
        m.live.event('output', preview['say_exactly'])
        m.live.event('end')
        assert m.game.history == ['h3e3']
        assert not any(call.args == ('cut', True) for call in m.live.send.call_args_list)

        # 2. Conversational Gemini answer with 3 coordinates (H3, E3, E7) extracts unique legal H3E3.
        m.hear('Dọn bàn')
        assert not m.game.history and m.game.red
        m.live.event('input', 'Nước này nên đi thế nào cho hay?')
        m.live.event('output', 'Bạn thử Pháo H3 sang E3 nhé, nhắm vào Tốt E7 ở giữa bàn.')
        m.live.event('end')
        assert m.reference() == 'H3E3'
        m.hear('Đánh nước đó giúp mình')
        assert m.game.history == ['h3e3']

        # 3. Conversational Gemini answer with traditional Vietnamese notation ("Pháo 2 bình 5").
        m.hear('Dọn bàn')
        assert not m.game.history and m.game.red
        m.live.event('input', 'Mình nên đi hướng nào cho chắc nhỉ?')
        m.live.event('output', 'Bạn thử Pháo 2 bình 5 nhé!')
        m.live.event('end')
        assert m.reference() == 'H3E3'
        m.hear('Đánh nước đấy đi')
        assert m.game.history == ['h3e3']

        # 4. Ambiguous Gemini answer mentioning 2 different legal moves does NOT auto-move.
        m.hear('Dọn bàn')
        assert not m.game.history and m.game.red
        m.live.event('input', 'Mình nên đi gì?')
        m.live.event('output', 'Bạn có thể đi H3 sang E3 hoặc B3 sang E3.')
        m.live.event('end')
        assert m.reference() is None
        m.hear('Đánh nước đó đi')
        assert not m.game.history
    finally:
        m.close()


def test_va_confidence_fusion_dmello_confusion_emotivector_and_f0():
    from hri_face_voice.face import ExpressionClassifier
    from hri_live_voice.playback import ProsodyTracker, _estimate_f0
    from hri_xiangqi.adaptation import MoodWindow, adapt
    from hri_xiangqi.debug import AFFECT_STATES

    # 1. Visual probability details yield confidence + Russell Valence-Arousal.
    clf = ExpressionClassifier.__new__(ExpressionClassifier)
    clf.min_confidence = 0.45
    happy = np.array([0.02, 0.01, 0.01, 0.80, 0.12, 0.02, 0.02], dtype=np.float64)
    det = clf.classify_probabilities_details(happy)
    assert det['label'] == 'vui' and det['confidence'] == pytest.approx(0.80, abs=0.01)
    assert det['valence'] > 0.5 and det['arousal'] > 0.2

    # 2. Pitch F0 estimator tracks pure tone accurately and rejects silence.
    t = np.arange(640, dtype=np.float32) / 16000.0
    tone_200 = 2000.0 * np.sin(2.0 * np.pi * 200.0 * t)
    f0 = _estimate_f0(tone_200, 16000)
    assert f0 is not None and 190.0 <= f0 <= 210.0
    assert _estimate_f0(np.zeros(640, dtype=np.float32), 16000) is None

    tracker = ProsodyTracker()
    for _ in range(3):
        out = None
        for _ in range(12):
            out = tracker.feed(tone_200.astype('<i2').tobytes()) or out
        for _ in range(ProsodyTracker.END_SILENCE_FRAMES):
            out = tracker.feed(bytes(1280)) or out
    assert out is not None and out['f0_hz'] is not None and 'arousal' in out and 'confidence' in out

    # 3. Confidence-weighted fusion: noisy low-coverage visual loses weight to high-confidence speech.
    w_noisy = MoodWindow()
    for i in range(10):
        w_noisy.add('buon', 50 - (9 - i) * 0.5)
    for i in range(5):
        w_noisy.add('khong_ro', 45 + i * 0.5)
    w_noisy.add_speech(88, 49, 'hao_hung', confidence=0.95)
    obs_noisy = w_noisy.observe(50, 0)
    assert obs_noisy['channels']['speech']['weight'] > obs_noisy['channels']['visual']['weight']
    assert obs_noisy['valence'] > 0.0

    # 4. D'Mello & Graesser (2012): first tough slow turn -> 'confused' (hold Elo, extend nudge);
    #    second consecutive stuck turn -> escalates to 'frustrated'.
    w_dm = MoodWindow()
    obs_conf = w_dm.observe(
        50,
        24,
        baseline_think=12.0,
        last_grade={'excluded': '', 'loss_cp': 60, 'challenge_elo': 1500, 'mate_swing': False},
        in_check=True,
    )
    assert obs_conf['affect_state'] == 'confused'
    assert adapt(obs_conf, None, 'auto')['emotion_delta'] == 0

    w_dm.record_state('confused', 50)
    obs_frust = w_dm.observe(
        70,
        25,
        baseline_think=12.0,
        last_grade={'excluded': '', 'loss_cp': 210, 'challenge_elo': 1500, 'mate_swing': False},
        in_check=True,
    )
    assert obs_frust['affect_state'] == 'frustrated'

    # 5. Leite Emotivector: sudden negative eval swing activates pacing & lowers valence / raises arousal.
    w_emo = MoodWindow()
    obs_shock = w_emo.observe(50, 5, eval_swing=-320.0)
    assert obs_shock['channels']['pacing']['active']
    assert obs_shock['valence'] < 0.0 and obs_shock['arousal'] > 0.0
    assert 'confused' in AFFECT_STATES

    # 6. Match extends nudge_delay and uses patient tone during 'confused'.
    m = Match(offline=True)
    try:
        m.think_times.extend([10.0, 12.0])
        m.started = monotonic() - 25.0
        m.game.check = True
        assert m.observe()['affect_state'] == 'confused'
        assert 'không gian' in m.tone()
        assert m.nudge_delay() > 24.0
    finally:
        m.close()


def test_actor_attribution_surrender_winner_and_stale_appraisal_cancellation():
    from hri_xiangqi.coach import move_event_fact

    m = Match(audio=True)
    m.live.ready = True
    m.live.audio = m.live.sound = True
    m.live.send = Mock(return_value=True)
    m.pool.submit = lambda fn, fen, legal, level: _immediate(
        [('H3E3', 80), ('B3E3', 75)] if fn is evaluate else list(legal[:1])
    )
    try:
        # 1. Black opening reply sends third-person react with actor='may' and NO 'Mình'.
        m.play('H3E3')
        m.tick()
        m.live.event('decision', {'request': m.live.request_id, 'option': 1})
        m.tick()
        assert len(m.game.turns) == 2 and not m.game.turns[-1].red
        assert m.partner.note is not None and m.partner.note.actor == 'may'
        assert 'Mây (quân Đen)' in m.partner.note.fact
        assert 'Mình' not in m.partner.note.fact
        m.partner.note = replace(m.partner.note, when=monotonic() - 1)
        m.tick()
        kind, payload = m.live.send.call_args.args
        assert kind == 'react' and payload['actor'] == 'may'
        assert 'Mây (quân Đen)' in payload['fact'] and 'Mình' not in payload['fact']

        # 2. prompt_for() and board() clearly attribute Black's move to Mây (Đen).
        prompt = m.live.prompt_for('Mình đi gì tiếp nhỉ?')
        assert 'Mây (Đen) vừa đi' in prompt
        assert 'Mình vừa đi' not in prompt
        pkt = m.live.board()
        assert pkt['recent'][-1]['who'] == 'Mây (Đen)'
        assert pkt['recent'][0]['who'] == 'Người chơi (Đỏ)'
        assert len(json.dumps(pkt, ensure_ascii=False).encode()) < 3900

        # 3. Red appraisal uses actor='player' with third-person fact and cancels when stale.
        m.live.reset_turn()
        m.live.send.reset_mock()
        m.game.commit(m.game.plan('B3B10'))
        fact_red = move_event_fact(m.game)
        assert 'Người chơi (quân Đỏ)' in fact_red and 'Mình' not in fact_red
        m.comment(
            'Bạn bắt gọn Mã ở B10 bằng Pháo rồi, hay đấy.',
            fact=fact_red,
            actor='player',
            version=m.command_version(),
        )
        # If board advances (e.g. Black moves) before delayed appraisal fires -> cancel it.
        m.game.commit(m.game.plan(m.game.legal[0]))
        m.partner.note = replace(m.partner.note, when=monotonic() - 1)
        m.tick()
        m.live.send.assert_not_called()

        # When version still matches -> fires react with actor='player'.
        m.game.commit(m.game.plan('H1G3' if 'H1G3' in m.game.legal else m.game.legal[0]))
        fact_red2 = move_event_fact(
            m.game, {'excluded': '', 'loss_cp': 0, 'challenge_elo': 1550, 'mate_swing': False}
        )
        assert 'Người chơi (quân Đỏ)' in fact_red2 and 'sắc' in fact_red2
        assert 'Elo' not in fact_red2 and 'cp' not in fact_red2.lower()
        m.comment(
            'Nước Mã ở G3 sắc thật.',
            fact=fact_red2,
            actor='player',
            version=m.command_version(),
        )
        m.partner.note = replace(m.partner.note, when=monotonic() - 1)
        m.tick()
        kind, payload = m.live.send.call_args.args
        assert kind == 'react' and payload['actor'] == 'player'

        # 4. Surrender parsing variants + unambiguous winner via recall (typed/UI) and say_exactly (voice).
        assert classify('Cho mình đầu hàng nhé', Game(), spoken=True)[0] == 'surrender'
        assert classify('Mình xin đầu hàng', Game(), spoken=True)[0] == 'surrender'
        assert classify('Cho em xin thua', Game(), spoken=True)[0] == 'surrender'

        m.live.reset_turn()
        m.live.send.reset_mock()
        m.positions = m.game.positions.copy()  # The fixture committed moves directly above.
        m.hear('Cho mình đầu hàng nhé')
        assert m.game.result == 'black'
        assert m.partner.note is not None and m.partner.note.exact is True
        assert 'đầu hàng' in m.partner.note.line and 'mình thắng' in m.partner.note.line
        m.partner.note = replace(m.partner.note, when=monotonic() - 1)
        m.tick()
        kind, spoken_line = m.live.send.call_args.args
        assert kind == 'recall' and 'mình thắng' in spoken_line

        post_prompt = m.live.prompt_for('Ai thắng ván này?')
        assert 'Mây (Đen) thắng' in post_prompt
        post_board = m.live.board()
        assert post_board['winner'] == 'Mây (Đen) thắng'
        assert len(json.dumps(post_board, ensure_ascii=False).encode()) < 3900

        # Voice surrender preview also clearly states Mây won.
        m.hear('Ván mới')
        m.play('H3E3')
        m.live.reset_turn()
        m.live.event('input', 'Mình xin đầu hàng.')
        preview = m.live.board()
        assert 'đầu hàng' in preview['say_exactly'] and 'ván thắng' in preview['say_exactly']
    finally:
        m.close()


def test_live_controller_echo_chunk_allows_leading_fillers_and_rejects_inverted_winner():
    scripts_dir = str(Path(__file__).resolve().parents[2] / 'hri_live_voice/scripts')
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    pytest.importorskip('google.genai')
    import live_controller

    c = live_controller.LiveController(True, xiangqi=True)
    c.echo = 'Ừ, bạn đầu hàng nên mình nhận ván thắng này nhé.'
    c.transcript = 'Ừ, bạn đầu hàng'
    assert c.echo_chunk(b'1234') == b'1234'

    c.clear_echo()
    c.echo = 'Ok, mình xếp lại bàn mới ngay nhé.'
    c.transcript = 'mình xếp lại bàn mới'
    assert c.echo_chunk(b'5678') == b'5678'

    c.clear_echo()
    c.echo = 'Ừ, bạn đầu hàng nên mình nhận ván thắng này nhé.'
    c.transcript = 'Chúc mừng bạn thắng'
    assert c.echo_chunk(b'1234') == b''


def test_comprehensive_hsemotion_blendshapes_text_negation_prosody_v3_and_10_states():
    from hri_face_voice.face import (
        BaselineCalibrator,
        BlendshapeTracker,
        ExpressionClassifier,
    )
    from hri_live_voice.playback import ProsodyTracker, _spectral_centroid
    from hri_xiangqi.adaptation import MoodWindow, adapt, speech_sentiment_details
    from hri_xiangqi.debug import AFFECT_STATES, LABELS
    from hri_xiangqi.text_emotion import get_text_emotion_classifier

    # 1. HSEmotion 10-dim output (8 logits + valence + arousal) + BlendshapeTracker fatigue/focus.
    clf = ExpressionClassifier.__new__(ExpressionClassifier)
    clf.min_confidence = 0.45
    clf.baseline = BaselineCalibrator()
    clf.blendshapes = BlendshapeTracker(window=5)
    # Fear logit dominates index 3 -> 'lo_lang'.
    raw_fear = np.array([0.0, 0.0, 0.0, 4.0, 0.0, 0.0, 0.0, 0.0, -0.60, 0.72], dtype=np.float32)
    det_fear = clf.classify_hsemotion_outputs(raw_fear)
    assert det_fear['label'] == 'lo_lang' and det_fear['valence'] < -0.5 and det_fear['arousal'] > 0.6

    # Focused brow-down + neutral/borderline sad separates 'tap_trung' from sadness!
    raw_border_sad = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 2.0, 2.2, 0.0, -0.25, 0.05], dtype=np.float32)
    focus_bs = {'browDownLeft': 0.35, 'browDownRight': 0.35, 'mouthSmileLeft': 0.0, 'mouthSmileRight': 0.0}
    for _ in range(4):
        det_focus = clf.classify_hsemotion_outputs(raw_border_sad, focus_bs)
    assert det_focus['label'] == 'tap_trung' and det_focus['focus'] >= 0.55

    # PERCLOS blinking triggers visual fatigue 'met_moi' with low arousal.
    bs_tired = BlendshapeTracker(window=5)
    for _ in range(5):
        out_t = bs_tired.update({'eyeBlinkLeft': 0.8, 'eyeBlinkRight': 0.8, 'jawOpen': 0.0})
    assert out_t['fatigue'] >= 0.45

    # 50/50 Ensemble (HSEmotion + MobileFaceNet) outputs shared 6-class label including 'lo_lang'.
    mfn_fear = np.array([0.02, 0.01, 0.82, 0.02, 0.08, 0.03, 0.02], dtype=np.float32)
    ens_det = clf.classify_ensemble_outputs(raw_fear, mfn_fear)
    assert ens_det['backend'] == 'ensemble' and ens_det['label'] == 'lo_lang'
    assert ens_det['valence'] < -0.5 and ens_det['arousal'] > 0.6

    # 2. Negation-aware Vietnamese lexicon + new expanded tags + 0% FPR on Xiangqi moves.
    neg_happy = speech_sentiment_details('Nước này không hay chút nào', use_onnx=False)
    assert neg_happy is not None and neg_happy['score'] < 40 and neg_happy['tag'] == 'cang_thang'
    relief = speech_sentiment_details('Đỡ căng hơn rồi', use_onnx=False)
    assert relief is not None and relief['score'] > 60
    assert speech_sentiment_details('Lo quá, sợ mất Xe', use_onnx=False)['tag'] == 'lo_lang'
    assert speech_sentiment_details('Rối quá, chưa hiểu nước này', use_onnx=False)['tag'] == 'boi_roi'
    assert speech_sentiment_details('Pháo 2 bình 5') is None
    assert speech_sentiment_details('Hoàn tác') is None
    if get_text_emotion_classifier().available:
        assert speech_sentiment_details('Mình buồn lắm luôn á') is not None

    # 3. ProsodyTracker v3 spectral centroid + speaker-normalized Z-score.
    t = np.arange(640, dtype=np.float32) / 16000.0
    low_tone = 1200.0 * np.sin(2.0 * np.pi * 180.0 * t)
    high_tone = 3800.0 * np.sin(2.0 * np.pi * 900.0 * t)
    c_lo = _spectral_centroid(low_tone)
    c_hi = _spectral_centroid(high_tone)
    assert c_lo is not None and c_hi is not None and c_hi > c_lo
    tr = ProsodyTracker()
    for _ in range(2):
        for _ in range(10):
            tr.feed(low_tone.astype('<i2').tobytes())
        for _ in range(ProsodyTracker.END_SILENCE_FRAMES):
            tr.feed(bytes(1280))
    for _ in range(12):
        tr.feed(high_tone.astype('<i2').tobytes())
    res = None
    for _ in range(ProsodyTracker.END_SILENCE_FRAMES):
        res = tr.feed(bytes(1280)) or res
    assert res is not None and res['calibrated'] and res['spectral_centroid_hz'] is not None
    assert res['score'] >= 65 and res['tag'] == 'nang_luong_cao'

    # 4. Expanded 10-state MoodWindow + add_visual_detail + adapt + tone + DebugView dicts.
    w_det = MoodWindow()
    for i in range(14):
        w_det.add_visual_detail(
            {
                'label': 'tap_trung',
                'valence': 0.02,
                'arousal': 0.15,
                'confidence': 0.85,
                'fatigue': 0.0,
                'focus': 0.80,
            },
            50 - (13 - i) * 0.5,
        )
    obs_f = w_det.observe(50, 10)
    assert obs_f['affect_state'] == 'focused'
    assert adapt(obs_f, None, 'auto')['emotion_delta'] == 0

    w_anx = MoodWindow()
    w_anx.add_speech(24, 49, 'lo_lang')
    obs_a = w_anx.observe(50, 5)
    assert obs_a['affect_state'] == 'anxious'

    w_exc = MoodWindow()
    w_exc.add_speech(92, 49, 'phan_khich')
    obs_e = w_exc.observe(50, 5)
    assert obs_e['affect_state'] == 'excited'
    assert adapt(obs_e, None, 'auto')['emotion_delta'] >= 80

    w_sur = MoodWindow()
    w_sur.add_speech(64, 49, 'ngac_nhien')
    assert w_sur.observe(50, 5)['affect_state'] == 'surprised'

    for key in (
        'excited',
        'flow',
        'surprised',
        'focused',
        'confused',
        'anxious',
        'frustrated',
        'bored',
        'tired',
        'balanced',
    ):
        assert key in AFFECT_STATES
    for key in ('tap_trung', 'lo_lang', 'met_moi', 'ngac_nhien'):
        assert key in LABELS


def test_idle_opening_nudge_afk_presence_pause_and_think_time_outlier_guard():
    # 1. Move 0 idle nudge welcomes calmly (never calls starting board "hơi căng") and accepts "Ừ".
    m = Match(offline=True)
    m.pool.submit = lambda fn, fen, legal, level: _immediate(list(legal))
    try:
        m.started = m.last_conversation = monotonic() - 60
        m.tick()
        assert m.partner.note is not None
        assert 'hơi căng' not in m.partner.note.line
        assert 'khai cuộc' in m.partner.note.line or 'thong thả' in m.partner.note.line
        m.partner.note = replace(m.partner.note, when=monotonic() - 1)
        m.tick()
        m.hear('Ừ')
        m.tick()
        assert m.hint is not None and not m.game.turns
    finally:
        m.close()

    # 2. Check position nudge mentions "chiếu".
    m_chk = Match(offline=True)
    try:
        m_chk.game.check = True
        m_chk.game.turns = [SimpleNamespace(move='E10E9', red=False, label='Tướng E10 → E9', steps=(object(),))]
        m_chk.started = m_chk.last_conversation = monotonic() - 60
        m_chk.tick()
        assert m_chk.partner.note is not None and 'chiếu' in m_chk.partner.note.line
    finally:
        m_chk.close()

    # 3. Active camera seeing no face ('khong_ro') sets presence='absent', does NOT label 'bored',
    #    suppresses idle nudge while away, and welcomes back after >=25s without polluting think_times.
    m_afk = Match(offline=True)
    try:
        now = monotonic()
        for i in range(10):
            m_afk.mood.add('khong_ro', now - (9 - i) * 0.5)
        obs = m_afk.observe()
        assert obs['presence'] == 'absent' and obs['affect_state'] != 'bored'
        m_afk.started = m_afk.last_conversation = now - 60
        m_afk.tick()
        assert m_afk.absent_since is not None and m_afk.partner.note is None

        # Also verify continuous 'mat_tap_trung' with no clear face is treated as absent, not bored.
        m_afk.mood.samples.clear()
        for i in range(10):
            m_afk.mood.add('mat_tap_trung', now - (9 - i) * 0.5)
        obs_away = m_afk.observe()
        assert obs_away['presence'] == 'absent' and obs_away['affect_state'] != 'bored'

        # Player returns after 30s -> welcome back once, mark turn paused (no think_times outlier).
        m_afk.absent_since = now - 30.0
        m_afk.mood.samples.clear()
        for i in range(10):
            m_afk.mood.add('binh_thuong', now - (9 - i) * 0.5)
        m_afk.tick()
        assert m_afk.absent_since is None and m_afk.was_paused_this_turn
        assert m_afk.partner.note is not None and 'quay lại' in m_afk.partner.note.line
        assert m_afk.partner.note.exact is True
    finally:
        m_afk.close()

    # 4. Conversational pause/resume suspends nudges and excludes paused time from think_times.
    for phrase in ('Đợi mình chút nhé', 'Mình bận chút', 'Tạm dừng'):
        assert classify(phrase, Game(), spoken=True)[0] == 'pause'
    for phrase in ('Mình quay lại rồi', 'Tiếp tục', 'Đánh tiếp đi'):
        assert classify(phrase, Game(), spoken=True)[0] == 'resume'
    assert classify('Chơi tiếp', Game(), spoken=True)[0] == 'leave_quiz'

    m_p = Match(offline=True)
    try:
        m_p.started = monotonic() - 5.0
        m_p.hear('Đợi mình chút nhé')
        assert m_p.paused and 'tạm dừng' in m_p.status.lower()
        m_p.pause_started = monotonic() - 120.0
        m_p.last_conversation = monotonic() - 120.0
        m_p.tick()
        assert m_p.partner.note is None
        assert m_p.observe()['thinking_seconds'] < 15
        m_p.hear('Mình quay lại rồi')
        assert not m_p.paused
        m_p.play('H3E3')
        assert not m_p.think_times  # paused turn never pollutes cadence baseline
    finally:
        m_p.close()

    # 5. Declining a nudge widens nudge_delay; touch_activity cancels pending invitation.
    m_d = Match(offline=True)
    try:
        base_delay = m_d.nudge_delay()
        m_d.dialogue.invitation = (m_d.command_version(), monotonic(), 'hint')
        m_d.hear('Chưa cần đâu')
        assert m_d.nudge_declines == 1
        assert m_d.nudge_delay() == base_delay + 20.0
        m_d.comment('Mình gợi ý một nước nhé?', invitation='hint')
        assert m_d.partner.note is not None
        m_d.touch_activity()
        assert m_d.partner.note is None
    finally:
        m_d.close()

    # 6. Unpaused AFK outlier (>90s) is excluded from think_times.
    m_out = Match(offline=True)
    try:
        m_out.started = monotonic() - 180.0
        m_out.play('H3E3')
        assert not m_out.think_times
    finally:
        m_out.close()


def test_debug_snapshot_and_full_telemetry_fields():
    published = []
    m = Match(offline=True, publish=published.append)
    try:
        now = monotonic()
        for i in range(12):
            m.mood.add_visual_detail(
                {
                    'label': 'tap_trung',
                    'confidence': 0.88,
                    'valence': 0.05,
                    'arousal': 0.15,
                    'fatigue': 0.10,
                    'focus': 0.78,
                    'backend': 'ensemble',
                },
                now - (11 - i) * 0.5,
            )
        m.live.event(
            'prosody',
            {
                'score': 74,
                'tag': 'hao_hung',
                'f0_hz': 210.5,
                'spectral_centroid_hz': 1120.0,
                'energy_ratio': 1.25,
                'active_ratio': 0.72,
                'arousal': 0.62,
                'confidence': 0.85,
                'calibrated': True,
            },
        )
        m.hear('Lo quá, sợ mất Xe mất thôi!')
        snap = m.debug_snapshot()
        encoded = json.dumps(snap, ensure_ascii=False)
        assert encoded
        obs = snap['observation']
        assert obs['visual_backend'] == 'ensemble'
        assert obs['visual_fatigue'] == pytest.approx(0.10, abs=0.01)
        assert obs['visual_focus'] == pytest.approx(0.78, abs=0.01)
        assert obs['presence'] == 'present'
        assert isinstance(obs['behavior_counts'], dict)
        assert isinstance(obs['state_trail'], list)
        assert snap['last_text_emotion'] is not None
        assert 'latency_ms' in snap['last_text_emotion']
        assert snap['last_text_emotion']['source'] in ('lexicon', 'onnx')
        assert snap['last_prosody']['f0_hz'] == 210.5
        assert snap['last_prosody']['spectral_centroid_hz'] == 1120.0
        assert len(snap['events']) >= 2
        assert 'nudge_delay_s' in snap and 'eval_swing' in snap
        # Non-debug ROS state must continue omitting private telemetry.
        assert 'player_elo' not in published[-1]['adaptation']
        assert 'visual_backend' not in published[-1]['adaptation']
    finally:
        m.close()


def test_recalibrated_elo_no_inflation_decaying_k_and_monotonic_affect_adapt():
    from hri_xiangqi.adaptation import (
        MoodWindow,
        adapt,
        grade,
        k_factor,
        speech_sentiment_details,
    )

    # 1. Experience-decayed K-factor stabilizes long-term profiles.
    assert k_factor(0) == 160 and k_factor(10) == 90 and k_factor(30) == 54 and k_factor(60) == 32

    # 2. Losing a full pawn (100 cp) at 1200 decreases Elo (no pawn-loss inflation),
    #    and beginner blunders (~180 cp avg over 30 moves) settle well below 1000.
    mid = [(f'g{i}', 100) for i in range(8)] + [('pawn_loss', 0)] + [(f'b{i}', -120) for i in range(26)]
    r_pawn = grade({'player_elo': 1200, 'rated_moves': 10}, 'pawn_loss', mid)
    assert r_pawn['rating_change'] < 0

    beg = None
    for idx in range(30):
        good_n = (12, 8, 5, 3, 2)[idx % 5]
        s = [(f'g{i}', 100) for i in range(good_n)] + [('play', -80)] + [(f'b{i}', -120) for i in range(32 - good_n)]
        s.sort(key=lambda item: -item[1])
        beg = grade(beg, 'play', s)
    assert beg['player_elo'] < 950

    # 3. Critical bored fix: "Ván này dễ quá, chán quá!" (score=32, hint='buon') MUST raise Elo (+100).
    w_b = MoodWindow()
    sent = speech_sentiment_details('Ván này dễ quá, chán quá!', use_onnx=False)
    w_b.add_speech(sent['score'], 49, sent['tag'])
    obs_b = w_b.observe(50, 5)
    assert obs_b['affect_state'] == 'bored'
    assert adapt(obs_b, {'player_elo': 1200, 'rated_moves': 5}, 'auto')['emotion_delta'] == 100

    # 4. Monotonic anxious easing across score 41 -> 39 -> 20 (no inverted jump).
    deltas = []
    for sc in (41, 39, 20):
        obs_a = {
            'emotion_score': sc,
            'expression_hint': 'binh_thuong' if sc >= 40 else 'buon',
            'emotion_source': 'speech',
            'affect_state': 'anxious',
        }
        deltas.append(adapt(obs_a, {'player_elo': 1200, 'rated_moves': 5}, 'auto')['emotion_delta'])
    assert deltas == [-80, -80, -120]

    # 5. Visual PERCLOS tired eases even when resting face score is neutral (~48).
    obs_tired_cam = {
        'emotion_score': 48,
        'expression_hint': 'binh_thuong',
        'emotion_source': 'camera',
        'affect_state': 'tired',
    }
    assert adapt(obs_tired_cam, {'player_elo': 1200, 'rated_moves': 5}, 'auto')['emotion_delta'] == -120

    # 6. Smooth return from frustrated (-240) to balanced (0) steps via -120 -> 0,
    #    while lost signal ('default') returns immediately to 0.
    rating = {'player_elo': 1200, 'rated_moves': 10}
    frust = {'emotion_score': 0, 'expression_hint': 'buon', 'emotion_source': 'multimodal', 'affect_state': 'frustrated'}
    t1 = adapt(frust, rating, 'auto')
    t2 = adapt(frust, rating, 'auto', t1)
    assert t1['applied_delta'] == -120 and t2['applied_delta'] == -240

    bal = {'emotion_score': 50, 'expression_hint': 'binh_thuong', 'emotion_source': 'multimodal', 'affect_state': 'balanced'}
    rec1 = adapt(bal, rating, 'auto', t2)
    rec2 = adapt(bal, rating, 'auto', rec1)
    assert rec1['applied_delta'] == -120 and rec2['applied_delta'] == 0

    lost = {'emotion_score': None, 'expression_hint': 'khong_ro', 'emotion_source': 'default', 'affect_state': 'balanced'}
    assert adapt(lost, rating, 'auto', t2)['applied_delta'] == 0


def test_flexible_vietnamese_capture_moves_and_grounded_board_tactics():
    from hri_xiangqi.coach import board_tactics
    from hri_xiangqi.speech import ask_source, discussed

    # 1. Exact screenshot scenario 1: "pháo b3 ăn mã b10" on initial board (B8 is screen!).
    g0 = Game()
    assert classify('pháo b3 ăn mã b10', g0) == ('move', 'B3B10')
    assert classify('dùng pháo b3 ăn con mã ở b10', g0) == ('move', 'B3B10')
    assert classify('ăn mã b10', g0) == ('move', 'B3B10')
    assert classify('ăn b10', g0) == ('move', 'B3B10')
    assert classify('pháo trái ăn mã', g0) == ('move', 'B3B10')
    assert classify('tốt e4 tiến 1', g0) == ('move', 'E4E5')
    assert classify('mã h1 lên g3', g0) == ('move', 'H1G3')
    assert classify('pháo từ h3 sang e3', g0) == ('move', 'H3E3')

    # Ambiguous "pháo ăn mã" (both B3B10 and H3H10 exist) -> asks which cannon, then resolves.
    assert classify('pháo ăn mã', g0) == ('which', ('B3B10', 'H3H10'))
    assert classify('bên trái', g0, choices=('B3B10', 'H3H10')) == ('move', 'B3B10')

    # 2. Exact screenshot scenario 2: "pháo h7 ăn tốt" with cannon at H7, screen at F7, black pawn at E7.
    g_h7 = _fen_game('4k4/9/9/4pC1C1/9/9/9/9/9/4K4 w - - 0 1')
    assert classify('pháo h7 ăn tốt', g_h7) == ('move', 'H7E7')
    assert classify('dùng pháo h7 ăn tốt', g_h7) == ('move', 'H7E7')
    assert classify('h7 ăn tốt', g_h7) == ('move', 'H7E7')

    # Same-source, two-destination capture disambiguation (Pháo H7 can capture pawn at E7 or H10).
    g_two = _fen_game('4k2p1/9/7p1/4pC1C1/9/9/9/9/9/4K4 w - - 0 1')
    assert classify('pháo h7 ăn tốt', g_two) == ('which', ('H7E7', 'H7H10'))
    assert 'E7' in ask_source(g_two, ('H7E7', 'H7H10')) and 'H10' in ask_source(g_two, ('H7E7', 'H7H10'))
    assert classify('E7', g_two, choices=('H7E7', 'H7H10')) == ('move', 'H7E7')

    # Questions must NEVER execute as moves, and discussed() gives engine-verified ground truth.
    assert classify('Pháo B3 ăn Mã B10 có được không?', g0)[0] == 'chat'
    d2 = discussed(g0, 'Pháo B3 ăn Mã B10 có được không?')
    assert 'HỢP LỆ' in d2 and 'B8' in d2
    d1 = discussed(g_h7, 'Pháo H7 ăn được Tốt không?')
    assert 'H7E7' in d1 and 'ngòi F7' in d1
    d0 = discussed(g0, 'Giờ mình có ăn được quân nào không?')
    assert 'B3B10' in d0 and 'ngòi B8' in d0

    # 3. board_tactics + XiangqiLive.board() + prompt_for() carry verified captures/checks/threats <3900B.
    tac = board_tactics(g0)
    assert any('B3B10' in c and 'ngòi B8' in c for c in tac['captures'])
    m = Match(audio=True)
    try:
        pkt = m.live.board()
        assert 'captures' in pkt and any('B3B10' in c for c in pkt['captures'])
        assert len(json.dumps(pkt, ensure_ascii=False).encode()) < 3900
        prompt = m.live.prompt_for('Pháo B3 ăn Mã B10 được không?')
        assert 'HỢP LỆ' in prompt and 'ngòi B8' in prompt
    finally:
        m.close()


def test_mixed_file_number_capture_and_remember_single_cell_context():
    # 1. Exact screenshot input "pháo 2 ăn mã h10" executes directly as H3H10!
    g0 = Game()
    assert classify('pháo 2 ăn mã h10', g0) == ('move', 'H3H10')
    assert classify('pháo 2 ăn mã', g0) == ('move', 'H3H10')
    assert classify('pháo 8 ăn mã b10', g0) == ('move', 'B3B10')
    assert classify('pháo 2 sang e3', g0) == ('move', 'H3E3')
    assert classify('pháo 8 vào giữa', g0) == ('move', 'B3E3')
    assert classify('dùng pháo 2 ăn mã h10', g0) == ('move', 'H3H10')

    # 2. Even if discussed in chat with 1 cell mentioned ("h10"), remember() keeps H3H10
    #    so saying "đánh nước đó cho tôi" immediately executes H3H10!
    m = Match(audio=True)
    m.live.ready = True
    m.live.send = Mock(return_value=True)
    m.pool.submit = lambda fn, fen, legal, level: _immediate(
        [('H3H10', 80), ('H3E3', 70)] if fn is evaluate else list(legal[:1])
    )
    try:
        m.hear('Pháo 2 ăn mã H10 có được không?')
        m.live.event('output', 'Được luôn bạn ơi, Pháo H3 có thể ăn Mã H10 nhờ ngòi H8 đấy!')
        m.live.event('end')
        assert m.reference() == 'H3H10'
        m.hear('đánh nước đó cho tôi')
        assert m.game.history == ['h3h10']
    finally:
        m.close()
