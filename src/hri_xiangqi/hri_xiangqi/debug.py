"""Read-only diagnostics, created only by the terminal's --debug mode."""

import json
import os
import tkinter as tk
from pathlib import Path
from time import monotonic, strftime

from .adaptation import INITIAL_ELO, MAX_STEP_DELTA
from .coach import board_context
from .view import CREAM, DARK, FONT, GOLD, INK, JADE, LIGHT, LINE, MUTED, PAPER, SEA

AMBER = '#985021'
REASONS = {
    'no_signal': 'Chưa có tín hiệu rõ gần đây.',
    'warming': 'Cần 10 mẫu rõ trải trên ít nhất 5 giây.',
    'unclear': 'Cần ít nhất 60% mẫu rõ.',
    'mixed': 'Đợi 3 trong 5 mẫu gần nhất cùng xu hướng.',
    'reported': 'Ưu tiên lời người chơi trong lượt này.',
    'balanced': 'Điểm 40–60, giữ mức cân bằng.',
    'stable': 'Xu hướng đã ổn định.',
    'fused': 'Kết hợp đa kênh tự động.',
}
AFFECT_STATES = {
    'excited': ('Phấn khích', '#1b8a5a'),
    'flow': ('Hào hứng / Flow', SEA),
    'surprised': ('Bất ngờ', '#2f8a9c'),
    'focused': ('Tập trung sâu', '#4f7cac'),
    'confused': ('Bối rối tích cực', '#c28b2c'),
    'anxious': ('Lo lắng', '#b8763b'),
    'frustrated': ('Căng thẳng', '#b56641'),
    'bored': ('Chán / Êm', AMBER),
    'tired': ('Mệt mỏi', '#6d7a8c'),
    'balanced': ('Cân bằng', JADE),
}
SOURCES = {
    'camera': 'Camera',
    'player': 'Lời người chơi',
    'multimodal': 'Đa kênh',
    'speech': 'Cách nói',
    'prosody': 'Giọng điệu',
    'pacing': 'Nhịp chơi',
    'default': 'Không đủ mẫu',
}
CHANNEL_META = (
    ('visual', 'Khuôn mặt', SEA),
    ('speech', 'Cách nói', '#4f7cac'),
    ('prosody', 'Giọng điệu', '#8c6d8e'),
    ('pacing', 'Nhịp chơi', '#b5843c'),
)
EXCLUDED = {
    'forced': 'Chỉ có một nước hợp lệ',
    'assisted': 'Đã được gợi ý',
    'unavailable': 'Thiếu dữ liệu phân tích',
    'uninformative': 'Thế cờ ít phân biệt trình độ',
}
LABELS = {
    'vui': 'Vui',
    'buon': 'Buồn',
    'binh_thuong': 'Cân bằng',
    'tap_trung': 'Tập trung',
    'ngac_nhien': 'Bất ngờ',
    'lo_lang': 'Lo lắng',
    'cang_thang': 'Căng thẳng',
    'met_moi': 'Mệt mỏi',
    'khong_ro': 'Chưa rõ',
}
PRESENCE_LABELS = {'present': 'Có mặt', 'absent': 'Vắng mặt', 'unknown': 'Chưa có cam'}
MODES = {'auto': 'Tự động', 'easy': 'Nhẹ nhàng', 'normal': 'Cân bằng', 'hard': 'Hết sức'}
ROLES = {'friend': 'Bạn bè', 'coach': 'Huấn luyện', 'rival': 'Đối thủ'}


class DebugView:
    """Comprehensive scrollable HRI diagnostics separating live sensors from committed turns."""

    WIDTH, HEIGHT = 530, 1210

    def __init__(self, parent, match):
        self.match = match
        self.window = w = tk.Toplevel(parent)
        w.title('Mây  ·  Debug HRI')
        w.protocol('WM_DELETE_WINDOW', w.iconify)
        width, height = w.winfo_screenwidth(), w.winfo_screenheight()
        board_width = max(876, min(1070, width - self.WIDTH - 44))
        if width >= board_width + self.WIDTH:
            parent.geometry(f'{board_width}x{min(780, height - 75)}+0+36')
        view_h = min(860, height - 75)
        w.geometry(f'{self.WIDTH + 16}x{view_h}+{max(0, width - self.WIDTH - 24)}+36')
        w.resizable(False, True)
        body = tk.Frame(w, bg=PAPER)
        body.pack(fill='both', expand=True)
        self.canvas = c = tk.Canvas(body, bg=PAPER, bd=0, highlightthickness=0, width=self.WIDTH)
        self.scroll = sb = tk.Scrollbar(body, orient='vertical', command=c.yview)
        c.configure(yscrollcommand=sb.set, scrollregion=(0, 0, self.WIDTH, self.HEIGHT), yscrollincrement=28)
        c.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')
        for event, step in [('<Button-4>', -1), ('<Button-5>', 1)]:
            c.bind(event, lambda _, d=step: c.yview_scroll(d, 'units'))
        self.save_note = ''
        self.save_note_until = 0.0
        self.save_btn = tk.Button(
            c,
            text='Lưu JSON',
            command=self.export_snapshot,
            font=(FONT, 8, 'bold'),
            fg=DARK,
            bg=GOLD,
            activebackground=CREAM,
            bd=0,
            padx=8,
            pady=2,
            cursor='hand2',
        )
        self.next_update = 0
        self.previous = None
        self.update()

    def export_snapshot(self):
        runtime = Path(os.environ.get('XQ_RUNTIME') or (Path.cwd() / '.xiangqi'))
        try:
            runtime.mkdir(parents=True, exist_ok=True)
            out = runtime / f'debug_snapshot_{strftime("%Y%m%d_%H%M%S")}.json'
            out.write_text(
                json.dumps(self.match.debug_snapshot(), ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
            self.save_note = f'Đã lưu {out.name}'
        except OSError as ex:
            self.save_note = f'Lỗi lưu: {ex}'
        self.save_note_until = monotonic() + 4.0
        self.previous = None

    def text(self, x, y, label, size=10, color=INK, *, bold=False, right=False):
        self.canvas.create_text(
            x,
            y,
            text=label,
            anchor='e' if right else 'w',
            fill=color,
            font=(FONT, size, 'bold' if bold else 'normal'),
        )

    def section(self, y, title, right_text='', right_color=MUTED):
        edge = self.WIDTH - 22
        self.canvas.create_line(22, y - 16, edge, y - 16, fill=LINE)
        self.text(22, y, title, 11, bold=True)
        if right_text:
            self.text(edge, y, right_text, 9, right_color, bold=True, right=True)

    def update(self):
        now = monotonic()
        if now < self.next_update:
            return
        self.next_update = now + 0.25
        m = self.match
        live = m.observe()
        n = len(m.rounds)
        row = m.rounds[-1] if n else None
        note_active = self.save_note if now < self.save_note_until else ''
        events_sig = tuple(m.debug_events)[-6:]
        idle_sec = (
            int(max(0.0, now - max(m.started, m.last_conversation)))
            if m.started is not None
            else 0
        )
        state = (
            live,
            row,
            n,
            m.override,
            m.live.status,
            m.provider,
            bool(m.review),
            m.status,
            m.role,
            m.paused,
            m.offered,
            m.nudge_declines,
            m.last_text_emotion,
            m.last_prosody,
            events_sig,
            idle_sec,
            note_active,
        )
        if state == self.previous:
            return
        self.previous = state
        c, t = self.canvas, self.text
        c.delete('all')
        edge = self.WIDTH - 22

        # 1. Header
        c.create_rectangle(0, 0, self.WIDTH, 128, fill=DARK, outline='')
        t(22, 22, 'DEBUG HRI   /   CỜ TƯỚNG', 10, CREAM, bold=True)
        mode = MODES.get(m.override, f'Cố định {m.override}')
        role_txt = ROLES.get(m.role, m.role)
        t(edge - 82, 22, f'{mode}  ·  {role_txt}', 9, GOLD, bold=True, right=True)
        c.create_window(edge, 22, window=self.save_btn, anchor='e')
        rating = row['player_elo'] if row else INITIAL_ELO
        count = row['rated_moves'] if row else 0
        t(22, 54, 'Elo người chơi', 9, CREAM)
        t(22, 86, str(rating), 22, PAPER, bold=True)
        t(118, 90, f'{count} nước' if count else 'khởi điểm', 9, CREAM)
        t(252, 54, 'Elo Mây đã chọn', 9, CREAM)
        value = row['opponent_elo'] if row and row['reply_due'] else '—'
        t(252, 86, str(value), 22, GOLD, bold=True)
        t(edge, 90, f'Lượt {n}' if n else 'Chờ nước Đỏ', 9, CREAM, right=True)
        sub = note_active or f'Trạng thái: {m.status}   ·   Live: {m.live.status}   ·   Provider: {m.provider or "—"}'
        t(22, 114, sub, 8, GOLD if note_active else CREAM)

        # 2. Visual affect (8 labels + backend + blendshapes)
        score = live['emotion_score']
        affect_key = live.get('affect_state', 'balanced')
        affect_label, affect_color = AFFECT_STATES.get(affect_key, AFFECT_STATES['balanced'])
        t(22, 148, 'Khuôn mặt & Trạng thái hiện tại', 11, bold=True)
        t(edge, 148, f'{score if score is not None else "—"} / 100', 12, JADE, bold=True, right=True)
        t(22, 171, f'{affect_label}   ·   {REASONS[live["emotion_reason"]]}', 9, MUTED)
        parts = [
            ('Vui', live.get('smiles', 0), SEA),
            ('Bất ngờ', live.get('surprise_labels', 0), '#2f8a9c'),
            ('Tập trung', live.get('focused_labels', 0), '#4f7cac'),
            ('Bình thường', live.get('neutral_labels', 0), '#809a98'),
            ('Lo lắng', live.get('anxious_labels', 0), '#b8763b'),
            ('Căng thẳng', live.get('tense_labels', 0), '#b56641'),
            ('Buồn', live.get('sad_labels', 0), '#9e5a40'),
            ('Mệt mỏi', live.get('tired_labels', 0), '#6d7a8c'),
        ]
        c.create_rectangle(22, 189, edge, 199, fill=LIGHT, outline='')
        start = 22
        cols_x = (22, 144, 266, 390)
        for index, (label, amount, color) in enumerate(parts):
            end = start + amount * (edge - 22) / max(1, live['samples'])
            if amount:
                c.create_rectangle(start, 189, end, 199, fill=color, outline='')
            start = end
            row_i, col_i = divmod(index, 4)
            x = cols_x[col_i]
            ly = 216 + row_i * 19
            c.create_oval(x, ly - 4, x + 8, ly + 4, fill=color, outline='')
            t(x + 13, ly, f'{label}  {amount}', 8, INK if amount else MUTED, bold=bool(amount))
        presence_label = PRESENCE_LABELS.get(live.get('presence', 'unknown'), 'Chưa có cam')
        t(
            22,
            258,
            f'15s: {live["samples"]}/{live["total_samples"]} mẫu rõ  ·  {live["span_seconds"]:.1f}s  ·  Away {live.get("away_labels", 0)}  ·  {presence_label}',
            8,
            MUTED,
        )
        t(edge, 258, f'Suy nghĩ {live["thinking_seconds"]}s', 8, MUTED, right=True)
        vis_last = LABELS.get(live.get('visual_last_label', 'khong_ro'), live.get('visual_last_label', 'khong_ro'))
        t(
            22,
            277,
            f'Backend: {live.get("visual_backend", "none")}   ·   Nhãn cuối: {vis_last} ({round(live.get("visual_last_conf", 0.0) * 100)}%)   ·   '
            f'Fatigue: {round(live.get("visual_fatigue", 0.0) * 100)}%   ·   Focus: {round(live.get("visual_focus", 0.0) * 100)}%',
            8,
            INK,
        )

        # 3. Multimodal fusion & 2D Russell Circumplex
        self.section(310, 'Hợp nhất đa kênh & Không gian 2D', affect_label, affect_color)
        channels = live.get('channels', {})
        for idx, (ch_key, ch_name, ch_color) in enumerate(CHANNEL_META):
            cy = 337 + idx * 23
            info = channels.get(ch_key, {})
            active = bool(info.get('active'))
            ch_score = info.get('score')
            ch_weight = float(info.get('weight', 0.0))
            ch_conf = float(info.get('confidence', 0.0))
            ch_detail = str(info.get('detail', ''))
            if ch_key == 'prosody' and active:
                ch_detail = f'A={info["arousal"]:+.2f}'
            t(22, cy, ch_name, 9, INK if active else MUTED, bold=active)
            bar_x0, bar_x1 = 104, 240
            c.create_rectangle(bar_x0, cy - 4, bar_x1, cy + 4, fill=LIGHT, outline='')
            if active and ch_score is not None:
                fill_x = bar_x0 + (bar_x1 - bar_x0) * max(0.0, min(100.0, float(ch_score))) / 100.0
                c.create_rectangle(bar_x0, cy - 4, fill_x, cy + 4, fill=ch_color, outline='')
                t(
                    366,
                    cy,
                    f'{int(ch_score)} · {round(ch_weight * 100)}% ({round(ch_conf * 100)}%) {ch_detail[:8]}',
                    8,
                    ch_color,
                    bold=True,
                    right=True,
                )
            else:
                t(366, cy, f'— · 0%  {ch_detail[:10]}', 8, MUTED, right=True)
        vx0, vy0, vx1, vy1 = 382, 326, edge, 430
        vmx, vmy = (vx0 + vx1) / 2, (vy0 + vy1) / 2
        c.create_rectangle(vx0, vy0, vx1, vy1, fill=LIGHT, outline=LINE)
        c.create_line(vx0, vmy, vx1, vmy, fill=LINE)
        c.create_line(vmx, vy0, vmx, vy1, fill=LINE)
        c.create_text(vx0 + 4, vy0 + 8, text='Căng', anchor='w', fill=MUTED, font=(FONT, 7))
        c.create_text(vx1 - 4, vy0 + 8, text='Flow', anchor='e', fill=MUTED, font=(FONT, 7))
        c.create_text(vx0 + 4, vy1 - 8, text='Chán', anchor='w', fill=MUTED, font=(FONT, 7))
        c.create_text(vx1 - 4, vy1 - 8, text='Êm', anchor='e', fill=MUTED, font=(FONT, 7))
        val = max(-1.0, min(1.0, float(live.get('valence', 0.0))))
        aro = max(-1.0, min(1.0, float(live.get('arousal', 0.0))))
        px = vmx + val * (vx1 - vx0 - 14) / 2
        py = vmy - aro * (vy1 - vy0 - 14) / 2
        c.create_oval(px - 5, py - 5, px + 5, py + 5, fill=affect_color, outline=PAPER, width=1.5)
        trail = ' → '.join(live.get('state_trail') or ()) or '—'
        t(22, 430, f'Valence {val:+.2f}   ·   Arousal {aro:+.2f}   ·   Nguồn: {SOURCES.get(live["emotion_source"], live["emotion_source"])}', 8, MUTED)
        t(22, 449, f'Chuỗi trạng thái: {trail}', 8, MUTED)

        # 4. Text (ViSoBERT ONNX) & Prosody v3 details
        self.section(482, 'Chi tiết lời nói (ONNX / Lexicon) & Giọng điệu (Prosody v3)')
        te = m.last_text_emotion
        if te:
            t(
                22,
                507,
                f'Text [{te.get("source", "?")}]  {te.get("emotion", te.get("tag", ""))} ({te.get("tag")})  '
                f'score={te.get("score")}  conf={round(float(te.get("confidence", 0)) * 100)}%  '
                f'V={float(te.get("valence", 0)):+.2f} A={float(te.get("arousal", 0)):+.2f}  {te.get("latency_ms", 0)}ms',
                8,
                '#3b6088',
                bold=True,
            )
            t(22, 526, f'Câu gần nhất: “{te.get("text", "")}”', 8, MUTED)
        else:
            t(22, 507, 'Text: chưa có câu cảm xúc trong phiên này.', 8, MUTED)
            t(22, 526, 'Các lệnh cờ thuần (vd. “Pháo 2 bình 5”) được bỏ qua tự động.', 8, MUTED)
        pr = m.last_prosody
        if pr:
            cal = 'Đã hiệu chuẩn' if pr.get('calibrated') else 'Đang học nền'
            f0 = f'{pr["f0_hz"]}Hz' if pr.get('f0_hz') is not None else '—'
            cent = f'{pr["spectral_centroid_hz"]}Hz' if pr.get('spectral_centroid_hz') is not None else '—'
            t(
                22,
                548,
                f'Prosody [{cal}]  {pr.get("tag", "")}  score={pr.get("score")}  A={float(pr.get("arousal", 0)):+.2f}  '
                f'conf={round(float(pr.get("confidence", 0)) * 100)}%',
                8,
                '#6f5071',
                bold=True,
            )
            t(
                22,
                567,
                f'F0: {f0}   ·   Centroid: {cent}   ·   Energy: {pr.get("energy_ratio", "—")}×   ·   Active: {round(float(pr.get("active_ratio", 0)) * 100)}%',
                8,
                MUTED,
            )
        else:
            t(22, 548, 'Prosody: chưa có mẫu giọng nói qua mic.', 8, MUTED)

        # 5. Game context, pacing & idle/AFK state
        self.section(600, 'Ngữ cảnh cờ, Nhịp chơi & Idle / AFK')
        ctx = board_context(m.game)
        eval_cp = f'{m.last_eval_cp:+.0f}cp' if m.last_eval_cp is not None else '—'
        swing = f'{m.last_eval_swing:+.0f}cp' if m.last_eval_swing else '0cp'
        t(
            22,
            625,
            f'Giai đoạn: {ctx["phase"]}   ·   Lực lượng: {ctx["diff"]:+.1f}   ·   '
            f'Chiếu: {"Có" if m.game.check else "Không"}   ·   Eval: {eval_cp} (Δ {swing})',
            8,
            INK,
        )
        avg_t = f'{sum(m.think_times) / len(m.think_times):.1f}s' if m.think_times else '—'
        delay = m.nudge_delay()
        if m.paused:
            idle_txt = 'Đang tạm dừng'
        elif live.get('presence') == 'absent':
            idle_txt = 'Người chơi vắng mặt (hoãn nhắc)'
        elif m.offered:
            idle_txt = 'Đã nhắc lượt này'
        else:
            idle_txt = f'Nhắc sau {idle_sec} / {delay:.0f}s'
        t(
            22,
            645,
            f'Tốc độ TB: {avg_t}   ·   {idle_txt}   ·   Từ chối nhắc: {m.nudge_declines}',
            8,
            MUTED,
        )
        b_counts = live.get('behavior_counts') or {}
        b_str = ', '.join(f'{k}:{v}' for k, v in b_counts.items()) or 'không có'
        t(22, 665, f'Hành vi (180s): {b_str}', 8, MUTED)
        t(22, 685, f'Tone gửi Live: {m.tone()[:68]}', 8, MUTED)

        # 6. Red-move analysis & recent history
        self.section(720, 'Phân tích nước Đỏ', 'Đang chấm…' if m.review else m.status, JADE)
        if row:
            g = row['grade']
            reason = EXCLUDED.get(g['excluded'])
            if reason:
                detail = f'{g["move"]}   ·   {reason}. Giữ Elo.'
            else:
                detail = (
                    f'{g["move"]}   ·   Thế cờ {g["challenge_elo"]}   ·   '
                    f'Chất lượng {g["quality"]:.0%} / dự kiến {g["expected"]:.0%}'
                )
            t(22, 746, detail, 9)
            if not row['reply_due']:
                change = 'Ván đã kết thúc'
            elif row['level_source'] == 'manual':
                change = 'Đặt thủ công, bỏ qua cảm xúc'
            else:
                change = f'{row["target_elo"]}   ·   Áp dụng {row["applied_delta"]:+d} Elo'
                if row['target_elo'] != row['opponent_elo']:
                    change += f'   ·   Giới hạn ±{MAX_STEP_DELTA}'
            t(22, 769, 'Mục tiêu Mây    ' + change, 9, JADE, bold=True)
            source = SOURCES.get(row['emotion_source'], 'Không đủ mẫu')
            if row['slow_adjustment']:
                source += '  ·  Suy nghĩ lâu −5'
            t(22, 792, f'Ghi nhận    {source}   ·   {row["thinking_seconds"]} s suy nghĩ', 9, MUTED)
        else:
            t(22, 748, 'Chấm nước bạn tự đi sau khi bàn cờ xác nhận.', 9)
            t(22, 771, 'Nước gợi ý và nước bắt buộc được bỏ qua.', 8, MUTED)

        self.section(822, 'Năm lượt gần nhất')
        cols = (22, 120, 200, 290, 405, edge)
        for i, label in enumerate(('Nước', 'Mất cp', 'Δ Elo', 'Bạn', 'Cảm xúc', 'Mây')):
            t(cols[i], 847, label, 9, MUTED, right=i > 0)
        for i, entry in enumerate(reversed(m.rounds[-5:])):
            y = 873 + i * 26
            g = entry['grade']
            loss = 'Bí' if g.get('mate_swing') else g['loss_cp']
            values = (
                g['move'],
                loss,
                f'{g["rating_change"]:+d}',
                entry['player_elo'],
                entry['emotion_score'],
                entry['opponent_elo'] if entry['reply_due'] else None,
            )
            if i % 2 == 0:
                c.create_rectangle(14, y - 12, edge + 8, y + 12, fill=LIGHT, outline='')
            for j, item in enumerate(values):
                color = AMBER if j == 2 and g['rating_change'] < 0 else JADE if j in (2, 5) else INK
                t(cols[j], y, '—' if item is None else str(item), 9, color, right=j > 0, bold=i == 0)

        # 7. Recent HRI event feed
        self.section(1022, 'Nhật ký sự kiện HRI gần nhất', f'{len(m.debug_events)} sự kiện', MUTED)
        recent_events = list(reversed(list(m.debug_events)[-6:]))
        if recent_events:
            for i, (ts, tag, detail) in enumerate(recent_events):
                ey = 1047 + i * 22
                if i % 2 == 0:
                    c.create_rectangle(14, ey - 10, edge + 8, ey + 10, fill=LIGHT, outline='')
                t(22, ey, f'{ts:5.1f}s', 8, MUTED)
                t(68, ey, tag, 8, JADE if tag in ('MOVE', 'TEXT', 'PROSODY') else AMBER, bold=True)
                t(130, ey, detail, 8, INK)
        else:
            t(22, 1048, 'Chưa có sự kiện nào trong phiên này.', 8, MUTED)

        t(22, 1188, 'Cuộn chuột hoặc kéo thanh cuộn để xem hết   ·   Elo 600–2600   ·   Cân bằng 50', 8, MUTED)
