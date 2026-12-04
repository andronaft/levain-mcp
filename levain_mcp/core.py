"""Sourdough math: a Python port of the Levain app's calculator (Dart → Python).

- lib/feature/bakers_math.dart: DoughFormula.compute (baker's percentages, true hydration, sizing by dough weight),
  LevainBuild (levain built in 1 to 3 feeds), feedAmounts and FeedRatio (starter feeds, ratio at a hydration).
- lib/feature/schedule.dart: PlanFeed.guessPeak (how long a feed takes to peak, King Arthur Baking's warm-kitchen times).
- lib/feature/water_temp.dart: mixingWaterC (desired dough temperature, The Perfect Loaf's rule).

Pure functions on the user's numbers, no tables and no I/O. Weights are grams, temperatures °C.
"""
from dataclasses import dataclass, field

GRAMS_PER = {"g": 1.0, "kg": 1000.0, "oz": 28.349523125, "lb": 453.59237}  # lib/core/units.dart: gramsPerOunce


@dataclass(frozen=True)
class Part:
    """A flour's share of the bowl flour, or an add-in in % of the bowl flour with its own water in % of its weight."""
    name: str
    percent: float
    water: float = 0.0


@dataclass(frozen=True)
class Formula:
    """DoughFormula: sized by loaves × loaf weight, or by the bowl flour when by_flour is true."""
    loaves: int = 1
    loaf_weight: float = 900
    flour: float = 500
    by_flour: bool = False
    hydration: float = 75
    starter: float = 20
    salt: float = 2
    starter_hydration: float = 100
    count_starter: bool = False
    flours: tuple = ()
    inclusions: tuple = ()

    @property
    def starter_flour_share(self) -> float:
        return 1 / (1 + self.starter_hydration / 100)

    @property
    def flours_over(self) -> bool:
        return len(self.flours) >= 2 and sum(p.percent for p in self.flours[1:]) > 100


@dataclass
class Amounts:
    flour: float
    water: float
    starter: float
    salt: float
    starter_flour: float
    starter_water: float
    extra_water: float = 0.0
    inclusion_water: float = 0.0
    flours: list = field(default_factory=list)  # [(name, grams)]
    inclusions: list = field(default_factory=list)  # [(name, grams)]

    @property
    def inclusion_weight(self) -> float:
        return sum(g for _, g in self.inclusions)

    @property
    def total(self) -> float:
        return self.flour + self.water + self.starter + self.salt + self.inclusion_weight

    @property
    def total_flour(self) -> float:
        return self.flour + self.starter_flour

    @property
    def total_water(self) -> float:
        return self.water + self.starter_water + self.inclusion_water

    @property
    def true_hydration(self) -> float:
        return 0.0 if self.total_flour == 0 else self.total_water / self.total_flour * 100

    @property
    def water_negative(self) -> bool:
        return self.extra_water > 0


def _clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def compute(f: Formula) -> Amounts:
    """DoughFormula.compute, line for line."""
    h, st, s = f.hydration / 100, f.starter / 100, f.salt / 100
    inc = sum(p.percent for p in f.inclusions) / 100
    inc_w = sum(p.percent * _clamp(p.water, 0, 100) / 100 for p in f.inclusions) / 100
    a = st * f.starter_flour_share  # starter flour per gram of bowl flour
    if f.by_flour:
        bowl = f.flour
    else:
        total = f.loaves * f.loaf_weight
        per_gram = (1 + a) * (1 + h + s) + inc - inc_w if f.count_starter else 1 + h + st + s + inc - inc_w
        bowl = total / per_gram
    starter_g = st * bowl
    starter_flour = starter_g * f.starter_flour_share
    starter_water = starter_g - starter_flour
    base = bowl + starter_flour if f.count_starter else bowl
    inclusion_water = inc_w * bowl
    water = h * base - (starter_water if f.count_starter else 0) - inclusion_water
    return Amounts(
        flour=bowl,
        water=0.0 if water < 0 else water,
        extra_water=-water if water < 0 else 0.0,
        starter=starter_g,
        salt=s * base,
        starter_flour=starter_flour,
        starter_water=starter_water,
        inclusion_water=inclusion_water,
        flours=_split(f, bowl),
        inclusions=[(p.name, bowl * p.percent / 100) for p in f.inclusions],
    )


def _split(f: Formula, bowl: float) -> list:
    """The first flour takes what the others leave; others over 100 % are scaled down to fit."""
    if len(f.flours) < 2:
        return []
    others = sum(p.percent for p in f.flours[1:])
    first = _clamp(100 - others, 0, 100)
    scale = 100 / others if others > 100 else 1.0
    return [(f.flours[0].name, bowl * first / 100)] + [(p.name, bowl * p.percent * scale / 100) for p in f.flours[1:]]


# --- Starter feeds and the levain build -------------------------------------------------------------------------

@dataclass(frozen=True)
class FeedRatio:
    """Starter : flour : water by weight, e.g. 1:5:5."""
    starter: float
    flour: float
    water: float

    @property
    def hydration(self) -> float:
        return 0.0 if self.flour == 0 else self.water / self.flour * 100

    def at_hydration(self, percent: float) -> "FeedRatio":
        """Same starter : flour split, water set for [percent] hydration: 1:5:5 at 50 % → 1:5:2.5."""
        return FeedRatio(self.starter, self.flour, self.flour * percent / 100)

    @property
    def label(self) -> str:
        def n(v: float) -> str:
            return str(int(v)) if v == round(v) else f"{v:.1f}"
        return f"{n(self.starter)}:{n(self.flour)}:{n(self.water)}"


def feed_amounts(kept: float, r: FeedRatio) -> tuple:
    """feedAmounts: keep 20 g at 1:2:2 → 40 g flour, 40 g water. Returns (flour, water, total)."""
    if r.starter <= 0:
        return 0.0, 0.0, kept
    flour = kept * r.flour / r.starter
    water = kept * r.water / r.starter
    return flour, water, kept + flour + water


MAX_STAGES = 3
SMALL_SEED = 5.0  # g: less ripe starter than this is hard to weigh on a kitchen scale


@dataclass(frozen=True)
class Stage:
    seed: float
    flour: float
    water: float

    @property
    def total(self) -> float:
        return self.seed + self.flour + self.water


def levain_builds(needed: float, extra: float, r: FeedRatio, stages: int) -> list:
    """LevainBuild.builds: each build feeds everything the one before made, so nothing is left over; the last one
    totals needed + extra."""
    n = int(_clamp(stages, 1, MAX_STAGES))
    growth = 0 if r.starter <= 0 else (r.starter + r.flour + r.water) / r.starter
    if growth <= 0:
        return [Stage(0, 0, 0)]
    jar = (needed + extra) / growth ** n
    out = []
    for _ in range(n):
        b = Stage(jar, jar * r.flour / r.starter, jar * r.water / r.starter)
        out.append(b)
        jar = b.total
    return out


def guess_peak_minutes(r: FeedRatio, one_to_one_minutes: int = 5 * 60) -> int:
    """PlanFeed.guessPeak: 1:1:1 in about 5 h, then King Arthur Baking's warm-kitchen (~26 °C) times, about 8 h at
    1:2:2 and 12 h at 1:4:4, a straight line in between, 12 h for anything bigger."""
    f = 1.0 if r.starter <= 0 else r.flour / r.starter
    at2, at4 = 8 * 60, 12 * 60
    if f <= 1:
        d = one_to_one_minutes
    elif f <= 2:
        d = one_to_one_minutes + (at2 - one_to_one_minutes) * (f - 1)
    elif f <= 4:
        d = at2 + (at4 - at2) * ((f - 2) / 2)
    else:
        d = at4
    return int(max(d, one_to_one_minutes))


# --- Water temperature ------------------------------------------------------------------------------------------

DEFAULT_DDT_C = 25.0
DEFAULT_ROOM_C = 22.0
COLDEST_WATER_C = 2.0
WARMEST_WATER_C = 40.0


def mixing_water_c(ddt: float, room: float, flour: float | None = None, levain: float | None = None,
                   friction: float = 0) -> float:
    """mixingWaterC: water = DDT × 4 − (levain + flour + room + friction); flour and levain default to the room."""
    return ddt * 4 - (room if levain is None else levain) - (room if flour is None else flour) - room - friction


def c_to_f(c: float) -> float:
    return c * 9 / 5 + 32


def f_to_c(f: float) -> float:
    return (f - 32) * 5 / 9
