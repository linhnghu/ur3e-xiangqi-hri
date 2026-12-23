"""Read-only diagnostics, created only by the terminal's --debug mode."""

import tkinter as tk
from time import monotonic

from .adaptation import INITIAL_ELO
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
MODES = {'auto': 'Tự động', 'easy': 'Nhẹ nhàng', 'normal': 'Cân bằng', 'hard': 'Hết sức'}


class DebugView:
    """Separate the current rolling observation from each committed reply."""

    WIDTH, HEIGHT = 490, 845

    def __init__(self, parent, match):
        self.match = match
        self.window = w = tk.Toplevel(parent)
        w.title('Mây  ·  Debug')
        w.protocol('WM_DELETE_WINDOW', w.iconify)
        width, height = w.winfo_screenwidth(), w.winfo_screenheight()
        board_width = max(876, min(1070, width - self.WIDTH - 36))
        if width >= board_width + self.WIDTH:
            parent.geometry(f'{board_width}x{min(780, height - 75)}+0+36')
        w.geometry(f'{self.WIDTH}x{min(self.HEIGHT, height - 75)}+{max(0, width - self.WIDTH - 8)}+36')
        w.resizable(False, False)
        self.canvas = c = tk.Canvas(w, bg=PAPER, bd=0, highlightthickness=0)
        c.pack(fill='both', expand=True)
        c.configure(scrollregion=(0, 0, self.WIDTH, self.HEIGHT), yscrollincrement=24)
        for event, step in [('<Button-4>', -1), ('<Button-5>', 1)]:
            c.bind(event, lambda _, d=step: c.yview_scroll(d, 'units'))
        self.next_update = 0
        self.previous = None
        self.update()

    def text(self, x, y, label, size=10, color=INK, *, bold=False, right=False):
        self.canvas.create_text(
            x,
            y,
            text=label,
            anchor='e' if right else 'w',
            fill=color,
            font=(FONT, size, 'bold' if bold else 'normal'),
        )

    def update(self):
        now = monotonic()
        if now < self.next_update:
            return
        self.next_update = now + 0.25
        m = self.match
        live = m.observe()
        n = len(m.rounds)
        row = m.rounds[-1] if n else None
        state = (live, row, n, m.override, bool(m.review), m.status)
        if state == self.previous:
            return
        self.previous = state
        c, t = self.canvas, self.text
        c.delete('all')
        edge = self.WIDTH - 22
        c.create_rectangle(0, 0, self.WIDTH, 122, fill=DARK, outline='')
        t(22, 23, 'DEBUG    /    CỜ TƯỚNG', 10, CREAM, bold=True)
        mode = MODES.get(m.override, f'Cố định {m.override}')
        t(edge, 23, mode, 10, GOLD, bold=True, right=True)
        rating = row['player_elo'] if row else INITIAL_ELO
        count = row['rated_moves'] if row else 0
        t(22, 55, 'Elo người chơi', 10, CREAM)
        t(22, 87, str(rating), 22, PAPER, bold=True)
        t(119, 91, f'{count} nước' if count else 'khởi điểm', 9, CREAM)
        t(253, 55, 'Elo Mây đã chọn', 10, CREAM)
        value = row['opponent_elo'] if row and row['reply_due'] else '—'
        t(253, 87, str(value), 22, GOLD, bold=True)
        t(edge, 91, f'Lượt {n}' if n else 'Chờ nước Đỏ', 9, CREAM, right=True)
        t(22, 148, 'Biểu cảm hiện tại', 12, bold=True)
        score = live['emotion_score']
        t(edge, 148, f'{score if score is not None else "—"} / 100', 12, JADE, bold=True, right=True)
        t(
            22,
            175,
            LABELS[live['expression_hint']] + '   ·   ' + REASONS[live['emotion_reason']],
            9,
            MUTED,
        )
        parts = [
            ('Buồn', live['sad_labels'], '#b56641'),
            ('Bình thường', live['neutral_labels'], '#809a98'),
            ('Vui', live['smiles'], SEA),
        ]
        c.create_rectangle(22, 195, edge, 204, fill=LIGHT, outline='')
        start = 22
        for index, (label, amount, color) in enumerate(parts):
            end = start + amount * (edge - 22) / max(1, live['samples'])
            if amount:
                c.create_rectangle(start, 195, end, 204, fill=color, outline='')
            start = end
            x = (22, 164, 382)[index]
            c.create_oval(x, 219, x + 8, 227, fill=color, outline='')
            t(x + 15, 223, f'{label}  {amount}', 9, bold=True)
        t(
            22,
            249,
            f'15 giây qua   {live["samples"]}/{live["total_samples"]} mẫu rõ  ·  {live["span_seconds"]:.1f} s',
            9,
            MUTED,
        )
        t(edge, 249, f'Suy nghĩ  {live["thinking_seconds"]} s', 9, MUTED, right=True)
        c.create_line(22, 267, edge, 267, fill=LINE)
        t(22, 289, 'Đa kênh cảm xúc', 12, bold=True)
        affect_key = live.get('affect_state', 'balanced')
        affect_label, affect_color = AFFECT_STATES.get(affect_key, AFFECT_STATES['balanced'])
        t(edge, 289, affect_label, 10, affect_color, bold=True, right=True)
        channels = live.get('channels', {})
        for idx, (ch_key, ch_name, ch_color) in enumerate(CHANNEL_META):
            cy = 315 + idx * 21
            info = channels.get(ch_key, {})
            active = bool(info.get('active'))
            ch_score = info.get('score')
            ch_weight = float(info.get('weight', 0.0))
            ch_conf = float(info.get('confidence', 0.0))
            t(22, cy, ch_name, 9, INK if active else MUTED, bold=active)
            bar_x0, bar_x1 = 108, 250
            c.create_rectangle(bar_x0, cy - 4, bar_x1, cy + 4, fill=LIGHT, outline='')
            if active and ch_score is not None:
                fill_x = bar_x0 + (bar_x1 - bar_x0) * max(0.0, min(100.0, float(ch_score))) / 100.0
                c.create_rectangle(bar_x0, cy - 4, fill_x, cy + 4, fill=ch_color, outline='')
                t(
                    332,
                    cy,
                    f'{int(ch_score)} · {round(ch_weight * 100)}% ({round(ch_conf * 100)}%)',
                    8,
                    ch_color,
                    bold=True,
                    right=True,
                )
            else:
                t(332, cy, '— · 0%', 8, MUTED, right=True)
        # Mini 2D Russell Circumplex (Valence-Arousal) plot
        vx0, vy0, vx1, vy1 = 348, 304, edge, 404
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
        t(22, 402, f'Valence {val:+.2f}   ·   Arousal {aro:+.2f}', 8, MUTED)
        off = 158
        c.create_line(22, 270 + off, edge, 270 + off, fill=LINE)
        t(22, 296 + off, 'Phân tích nước Đỏ', 12, bold=True)
        t(edge, 296 + off, 'Đang chấm…' if m.review else m.status, 9, JADE, bold=True, right=True)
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
            t(22, 324 + off, detail, 9)
            if not row['reply_due']:
                change = 'Ván đã kết thúc'
            elif row['level_source'] == 'manual':
                change = 'Đặt thủ công, bỏ qua cảm xúc'
            else:
                change = f'{row["target_elo"]}   ·   Áp dụng {row["applied_delta"]:+d} Elo'
                if row['target_elo'] != row['opponent_elo']:
                    change += '   ·   Giới hạn ±180'
            t(22, 348 + off, 'Mục tiêu Mây    ' + change, 9, JADE, bold=True)
            source = SOURCES.get(row['emotion_source'], 'Không đủ mẫu')
            if row['slow_adjustment']:
                source += '  ·  Suy nghĩ lâu −5'
            t(22, 372 + off, f'Ghi nhận    {source}   ·   {row["thinking_seconds"]} s suy nghĩ', 9, MUTED)
        else:
            t(22, 329 + off, 'Chấm nước bạn tự đi sau khi bàn cờ xác nhận.', 10)
            t(22, 356 + off, 'Nước gợi ý và nước bắt buộc được bỏ qua.', 9, MUTED)
        c.create_line(22, 392 + off, edge, 392 + off, fill=LINE)
        t(22, 417 + off, 'Năm lượt gần nhất', 11, bold=True)
        cols = (22, 116, 193, 272, 381, edge)
        for i, label in enumerate(('Nước', 'Mất cp', 'Δ Elo', 'Bạn', 'Cảm xúc', 'Mây')):
            t(cols[i], 444 + off, label, 9, MUTED, right=i > 0)
        for i, entry in enumerate(reversed(m.rounds[-5:])):
            y = 470 + off + i * 27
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
                c.create_rectangle(14, y - 13, edge + 8, y + 13, fill=LIGHT, outline='')
            for j, item in enumerate(values):
                color = AMBER if j == 2 and g['rating_change'] < 0 else JADE if j in (2, 5) else INK
                t(cols[j], y, '—' if item is None else str(item), 9, color, right=j > 0, bold=i == 0)
        t(22, 611 + off, 'Elo ước lượng trong ván   ·   600–2600   ·   Điểm cân bằng 50', 9, MUTED)
