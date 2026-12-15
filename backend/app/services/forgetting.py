"""按学生和知识点在线更新指数曲线。参数为产品初值，非经过校准的考试预测。"""
from dataclasses import dataclass
from datetime import date, timedelta
from math import ceil, log2

TARGET = 0.85
TARGET_UNITS = -log2(TARGET)


@dataclass
class Recall:
    anchor: date | None = None
    half_life: float = 3 / TARGET_UNITS
    successes: int = 0
    lapses: int = 0
    needs_help: bool = False
    initial: float = 1.0

    def retention(self, day):
        elapsed = max(0, (day - self.anchor).days)
        return self.initial * 2 ** (-elapsed / self.half_life)

    def observe(self, day, outcome):
        if outcome == "正确":
            if self.anchor == day:
                return  # 同日重复成功不延后复习，也不抵消刚发生的失误
            if self.anchor:
                surprise = 1 - self.retention(day)
                # 间隔越久仍能独立提取，增长越大。历史失误多时保守延长。
                reliability = (self.successes + 2) / (self.successes + self.lapses + 2)
                gain = 1 + min(2.5, 7 * surprise) * reliability
                self.half_life = min(180 / TARGET_UNITS, self.half_life * gain)
            self.successes += 1
            self.needs_help = False
            self.initial = 1.0
        else:
            # 失败后压低半衰期。越出乎预期的错误，降幅越大。
            expected = self.retention(day) if self.anchor else 0.5
            credit = {"错误": 0.55, "部分正确": 0.75, "提示后答对": 0.9}[outcome]
            self.half_life = credit * (1.12 - 0.24 * expected) / TARGET_UNITS
            self.initial = {"错误": 0.45, "部分正确": 0.65, "提示后答对": 0.75}[outcome]
            self.lapses += 1
            self.needs_help = True
        self.anchor = day

    def estimate(self, today):
        days = max(1, ceil(self.half_life * log2(self.initial / TARGET) - 1e-9))
        due = self.anchor + timedelta(days=days)
        retention = self.retention(today)
        if self.needs_help:
            level = "需巩固"
        elif retention < 0.65:
            level = "待重新确认"
        elif self.successes >= 3 and days >= 10:
            level = "较稳定"
        elif self.successes >= 2:
            level = "逐渐熟练"
        else:
            level = "初步理解"
        return dict(level=level, due=due, due_now=today >= due,
                    retention=round(retention, 4), half_life=round(self.half_life, 2),
                    spaced_attempts=self.successes + self.lapses)
