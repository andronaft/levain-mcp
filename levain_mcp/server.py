"""Levain MCP: sourdough baker's math as a read-only MCP server (Python MCP SDK 2.x).

    pip install -r requirements.txt && python server.py      # http://127.0.0.1:8000/mcp
    python server.py --stdio                                 # for Claude Desktop, Cursor and other local clients
The Dre Dev MCP host imports this package next to the other apps' servers and mounts build_app() at /levain.

Pure arithmetic on the user's numbers: nothing is stored, nothing is logged with the inputs, nothing is sent anywhere.
"""
import dataclasses
import math
import os
import sys
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import core as s
from .links import AppLinks, WEBSITE_URL, app_links

MAX_WEIGHT = 1e6  # in the chosen unit: far above any bakery batch, low enough that no call can strain the server
MAX_PARTS = 10
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def _ro(title: str) -> ToolAnnotations:
    """READ_ONLY with the tool's title: directories (Claude's) read annotations.title."""
    return READ_ONLY.model_copy(update={"title": title})
Unit = Literal["g", "oz", "kg", "lb"]

server = MCPServer(
    name="levain",
    title="Levain: Sourdough Baker's Math",
    version="0.1.0",
    website_url=WEBSITE_URL,
    instructions=(
        "Sourdough bread math from baker's percentages, the same arithmetic as the Levain app: ingredient weights for "
        "a dough weight or a flour weight with the true hydration that counts the starter's own flour and water, "
        "baker's percentages and scaling of a recipe written in grams, starter feeding amounts for a ratio such as "
        "1:2:2 or 1:5:5, a levain built in one to three feeds, and the water temperature for a desired dough "
        "temperature. When the user gives no starter hydration assume 100 % (equal flour and water) and say so; ask "
        "for the dough or flour weight if neither is given. Give weights with their unit and pass on any warnings. "
        "Fermentation and peak times are estimates for a warm kitchen: the dough and the starter, not the clock, "
        "decide when they are ready."
    ),
)


def _round(x: float) -> float:
    return round(x, 2) if abs(x) < 100 else round(x, 1)


def _finite(*xs: float) -> None:
    if not all(math.isfinite(x) for x in xs):
        raise ToolError("The numbers are out of range: check the percentages and weights.")


class FlourIn(BaseModel):
    name: str = Field("", max_length=60, description="e.g. bread flour, whole wheat, rye, spelt")
    percent: float = Field(ge=0, le=100, allow_inf_nan=False,
                           description="Share of the bowl flour, %. The first flour takes whatever the others leave, "
                                       "so its own percent is ignored")


class AddInIn(BaseModel):
    name: str = Field("", max_length=60, description="e.g. seeds, olives, cheese, porridge, tangzhong")
    percent: float = Field(gt=0, le=500, allow_inf_nan=False, description="Weight in % of the bowl flour")
    water_percent: float = Field(0, ge=0, le=100, allow_inf_nan=False,
                                 description="How much of the add-in's own weight is water (a soaker, porridge or "
                                             "tangzhong); that water counts in the hydration, so less is poured in. "
                                             "0 for dry add-ins")


class Line(BaseModel):
    name: str
    weight: float
    bakers_percent: float = Field(description="Weight as % of the bowl flour")


class DoughResult(BaseModel):
    unit: str
    flour: float = Field(description="Flour to weigh into the bowl (the starter's flour not included)")
    water: float = Field(description="Water to pour in")
    starter: float = Field(description="Ripe starter or levain")
    salt: float
    flours: list[Line] = Field(description="The flour blend split, empty for a single flour")
    add_ins: list[Line]
    total_dough: float
    starter_flour: float
    starter_water: float
    total_flour: float = Field(description="Bowl flour + starter flour")
    total_water: float = Field(description="Water + starter water + water in the add-ins")
    true_hydration_percent: float = Field(description="All water ÷ all flour, starter included")
    per_loaf: float = Field(description="Dough per loaf")
    warnings: list[str]
    method: str
    more: AppLinks


def _lines(pairs: list, bowl_g: float, g: float) -> list[Line]:
    return [Line(name=n, weight=_round(w / g), bakers_percent=round(w / bowl_g * 100, 2) if bowl_g else 0.0)
            for n, w in pairs]


def _dough_result(f: s.Formula, a: s.Amounts, unit: str, loaves: int, how: str, content: str) -> DoughResult:
    g = s.GRAMS_PER[unit]
    _finite(a.flour, a.water, a.starter, a.salt, a.total, a.true_hydration)
    warnings = []
    if a.water_negative:
        warnings.append(("The starter and add-ins already hold more water than this hydration allows. Lower them or "
                         "raise the hydration." if a.inclusion_water > 0 else
                         "The starter alone holds more water than this hydration allows. Lower the starter or raise "
                         "the hydration.")
                        + f" No water is added and the dough comes out {_round(a.extra_water / g):g} {unit} wetter "
                          f"({a.true_hydration:.1f} % true hydration).")
    if f.flours_over:
        warnings.append("The flours after the first add up to more than 100 %: they were scaled down to fit the "
                        "flour total and the first flour gets none.")
    return DoughResult(
        unit=unit,
        flour=_round(a.flour / g), water=_round(a.water / g), starter=_round(a.starter / g), salt=_round(a.salt / g),
        flours=_lines(a.flours, a.flour, g), add_ins=_lines(a.inclusions, a.flour, g),
        total_dough=_round(a.total / g),
        starter_flour=_round(a.starter_flour / g), starter_water=_round(a.starter_water / g),
        total_flour=_round(a.total_flour / g), total_water=_round(a.total_water / g),
        true_hydration_percent=round(a.true_hydration, 1),
        per_loaf=_round(a.total / max(loaves, 1) / g),
        warnings=warnings,
        method=how,
        more=app_links(content),
    )


@server.tool(title="Sourdough dough weights from baker's percentages", annotations=_ro("Sourdough dough weights from baker's percentages"))
def calculate_sourdough_dough(
    size_by: Literal["dough_weight", "flour_weight"] = Field(
        "dough_weight", description="dough_weight = loaves × loaf_weight is the finished dough; flour_weight = "
                                    "flour_weight is the flour in the bowl"),
    loaves: int = Field(1, ge=1, le=10000, description="Number of loaves (or pizza balls) for size_by=dough_weight"),
    loaf_weight: float = Field(900, gt=0, le=MAX_WEIGHT, allow_inf_nan=False,
                               description="Dough per loaf, in unit (900 g is a typical boule)"),
    flour_weight: float = Field(500, gt=0, le=MAX_WEIGHT, allow_inf_nan=False,
                                description="Bowl flour, in unit, for size_by=flour_weight"),
    unit: Unit = Field("g", description="Unit of the weights, in and out"),
    hydration_percent: float = Field(75, ge=0, le=300, allow_inf_nan=False, description="Water, % of flour"),
    starter_percent: float = Field(20, ge=0, le=500, allow_inf_nan=False,
                                   description="Ripe starter (levain), % of the bowl flour; 10–25 % is usual"),
    salt_percent: float = Field(2, ge=0, le=20, allow_inf_nan=False, description="Salt, % of flour"),
    starter_hydration_percent: float = Field(100, ge=0, le=1000, allow_inf_nan=False,
                                             description="The starter's own water ÷ flour, %: 100 = equal weights "
                                                         "(1:1:1 feeds), 50 = stiff starter"),
    count_starter_in_hydration: bool = Field(
        False, description="True = hydration and salt are shares of all the flour, starter flour included, and the "
                           "starter's water counts towards the hydration (overall / total formula), so the dough hits "
                           "exactly the hydration given. False = shares of the bowl flour, as most home recipes write"),
    flours: list[FlourIn] = Field(default_factory=list, max_length=MAX_PARTS,
                                  description="Flour blend, e.g. bread flour (rest), 20 % whole wheat, 10 % rye"),
    add_ins: list[AddInIn] = Field(default_factory=list, max_length=MAX_PARTS,
                                   description="Seeds, olives, cheese, soakers: weight in % of the bowl flour"),
) -> DoughResult:
    """Grams (or ounces) of flour, water, starter and salt for a sourdough bread from baker's percentages, where every
    ingredient is a percentage of the flour weight (flour = 100 %), sized by total dough weight (loaves × loaf weight)
    or by flour weight. Gives the true hydration, which counts the flour and water inside the starter (levain), with an
    option to count the starter in the hydration (the total-formula method) so the dough hits exactly the hydration
    given; splits a flour blend (whole wheat, rye, spelt) and weighs add-ins, counting the water of soakers and
    porridge. Dough weight W = F × (1 + h + st + s + add-ins), or W = F × ((1 + a)(1 + h + s) + add-ins) with
    a = st ÷ (1 + starter hydration) when the starter is counted. Same arithmetic as King Arthur Baking's baker's
    percentage reference."""
    g = s.GRAMS_PER[unit]
    f = s.Formula(
        loaves=loaves, loaf_weight=loaf_weight * g, flour=flour_weight * g, by_flour=size_by == "flour_weight",
        hydration=hydration_percent, starter=starter_percent, salt=salt_percent,
        starter_hydration=starter_hydration_percent, count_starter=count_starter_in_hydration,
        flours=tuple(s.Part(p.name.strip() or ("Flour" if i == 0 else f"Flour {i + 1}"), p.percent)
                     for i, p in enumerate(flours)),
        inclusions=tuple(s.Part(p.name.strip() or f"Add-in {i + 1}", p.percent, p.water_percent)
                         for i, p in enumerate(add_ins)),
    )
    a = s.compute(f)
    how = ("Baker's percentages: every ingredient is a share of the flour (flour = 100 %). "
           + ("Hydration and salt are shares of all the flour, the starter's included, and the starter's water is "
              "taken off the water to add (total formula). " if count_starter_in_hydration else
              "Hydration and salt are shares of the bowl flour; the true hydration adds the starter's flour and "
              "water. ")
           + f"Starter at {starter_hydration_percent:g} % hydration is {s.Formula(starter_hydration=starter_hydration_percent).starter_flour_share * 100:.1f} % flour.")
    return _dough_result(f, a, unit, loaves if size_by == "dough_weight" else 1, how, "dough")


class RecipeLineIn(BaseModel):
    name: str = Field("", max_length=60)
    weight: float = Field(gt=0, le=MAX_WEIGHT, allow_inf_nan=False)


class AddInWeightIn(BaseModel):
    name: str = Field("", max_length=60)
    weight: float = Field(gt=0, le=MAX_WEIGHT, allow_inf_nan=False)
    water_percent: float = Field(0, ge=0, le=100, allow_inf_nan=False,
                                 description="How much of its weight is water (soaker, porridge), 0 when dry")


class Percentages(BaseModel):
    hydration_percent: float = Field(description="Bowl water ÷ bowl flour")
    starter_percent: float
    salt_percent: float
    true_hydration_percent: float = Field(description="All water ÷ all flour, starter and add-in water included")
    overall_salt_percent: float = Field(description="Salt ÷ all flour, starter flour included")
    prefermented_flour_percent: float = Field(description="Starter flour ÷ all flour")
    flours: list[Line]
    add_ins: list[Line]


class ScaledRecipe(BaseModel):
    percentages: Percentages
    scale_factor: float
    scaled: DoughResult


@server.tool(title="Baker's percentages of a recipe, and the recipe scaled", annotations=_ro("Baker's percentages of a recipe, and the recipe scaled"))
def scale_bread_recipe(
    flours: list[RecipeLineIn] = Field(min_length=1, max_length=MAX_PARTS,
                                       description="Flour(s) weighed into the bowl, not counting the starter's"),
    water: float = Field(ge=0, le=MAX_WEIGHT, allow_inf_nan=False, description="Water added to the bowl"),
    starter: float = Field(0, ge=0, le=MAX_WEIGHT, allow_inf_nan=False,
                           description="Starter, levain or another preferment (poolish = 100 % hydration)"),
    salt: float = Field(0, ge=0, le=MAX_WEIGHT, allow_inf_nan=False),
    add_ins: list[AddInWeightIn] = Field(default_factory=list, max_length=MAX_PARTS,
                                         description="Seeds, yeast, cheese, soakers…"),
    starter_hydration_percent: float = Field(100, ge=0, le=1000, allow_inf_nan=False,
                                             description="The starter's own water ÷ flour, %"),
    unit: Unit = Field("g", description="Unit of the weights, in and out"),
    target_dough_weight: float | None = Field(None, gt=0, le=MAX_WEIGHT, allow_inf_nan=False,
                                              description="Scale to this total dough weight"),
    target_flour_weight: float | None = Field(None, gt=0, le=MAX_WEIGHT, allow_inf_nan=False,
                                              description="Or scale to this bowl flour weight"),
    scale_factor: float | None = Field(None, gt=0, le=1000, allow_inf_nan=False,
                                       description="Or multiply by this (2 = double batch)"),
) -> ScaledRecipe:
    """Turns a bread recipe written in grams or ounces into baker's percentages (hydration, starter, salt and each flour
    and add-in as a share of the flour), works out the true or overall hydration with the flour and water inside the
    sourdough starter or poolish counted (prefermented flour, overall salt), and scales the recipe to a new total dough
    weight, a new flour weight or by a factor (double, half, a batch for several loaves). Overall hydration =
    (water + starter water) ÷ (flour + starter flour); dough weight scales as flour × Σ baker's percentages, as in
    King Arthur Baking's baker's percentage reference (French bread resized to 150 lb, a 100 % poolish counted into
    the overall formula)."""
    g = s.GRAMS_PER[unit]
    if sum(x is not None for x in (target_dough_weight, target_flour_weight, scale_factor)) > 1:
        raise ToolError("Give only one of target_dough_weight, target_flour_weight and scale_factor.")
    bowl = sum(fl.weight for fl in flours) * g
    pct = lambda w: w * g / bowl * 100  # noqa: E731
    others = [s.Part(fl.name.strip() or f"Flour {i + 2}", pct(fl.weight)) for i, fl in enumerate(flours[1:])]
    first = s.Part(flours[0].name.strip() or "Flour", 0)
    f = s.Formula(
        loaves=1, by_flour=True, flour=bowl, hydration=pct(water), starter=pct(starter), salt=pct(salt),
        starter_hydration=starter_hydration_percent,
        flours=(first, *others) if others else (),
        inclusions=tuple(s.Part(p.name.strip() or f"Add-in {i + 1}", pct(p.weight), p.water_percent)
                         for i, p in enumerate(add_ins)),
    )
    _finite(f.hydration, f.starter, f.salt)
    if f.hydration > 1000 or f.starter > 1000 or f.salt > 100 or any(p.percent > 1000 for p in f.inclusions):
        raise ToolError("Water, starter, salt or an add-in is over ten times the flour: check the weights and units.")
    as_written = s.compute(f)
    if target_dough_weight is not None:
        factor = target_dough_weight * g / as_written.total
    elif target_flour_weight is not None:
        factor = target_flour_weight * g / bowl
    else:
        factor = scale_factor or 1.0
    scaled_f = dataclasses.replace(f, flour=bowl * factor)
    scaled = s.compute(scaled_f)
    tf = as_written.total_flour
    perc = Percentages(
        hydration_percent=round(f.hydration, 2), starter_percent=round(f.starter, 2), salt_percent=round(f.salt, 2),
        true_hydration_percent=round(as_written.true_hydration, 2),
        overall_salt_percent=round(as_written.salt / tf * 100, 2) if tf else 0.0,
        prefermented_flour_percent=round(as_written.starter_flour / tf * 100, 2) if tf else 0.0,
        flours=_lines(as_written.flours, as_written.flour, g) or [Line(name=first.name, weight=_round(bowl / g),
                                                                       bakers_percent=100.0)],
        add_ins=_lines(as_written.inclusions, as_written.flour, g),
    )
    how = (f"Scaled × {factor:.4g}: every weight is a fixed share of the flour, so all of them change by the same "
           f"factor. Starter at {starter_hydration_percent:g} % hydration counted into the true hydration.")
    return ScaledRecipe(percentages=perc, scale_factor=round(factor, 6),
                        scaled=_dough_result(scaled_f, scaled, unit, 1, how, "scale"))


def _ratio(text: str) -> s.FeedRatio:
    """FeedRatio.tryParse: "1:5:5" → 1 : 5 : 5 by weight."""
    parts = text.replace(" ", "").split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        nums = []
    if len(nums) != 3 or not all(math.isfinite(x) and 0 <= x <= 1000 for x in nums):
        raise ToolError("ratio must be starter:flour:water by weight, three numbers from 0 to 1000, e.g. 1:2:2.")
    if nums[0] <= 0:
        raise ToolError("The starter part of the ratio must be more than 0.")
    return s.FeedRatio(*nums)


RATIO_FIELD = Field("1:1:1", min_length=5, max_length=20,
                    description="Starter : flour : water by weight, e.g. 1:1:1, 1:2:2, 1:5:5, 1:10:10")


class FeedResult(BaseModel):
    unit: str
    ratio: str
    kept_starter: float
    flour: float
    water: float
    total: float
    starter_hydration_percent: float = Field(description="Water ÷ flour of the feed, %")
    peaks_in_about_hours: float = Field(description="Typical time to peak at about 26 °C / 78 °F; cooler is slower")
    note: str
    more: AppLinks


@server.tool(title="Sourdough starter feeding amounts for a ratio", annotations=_ro("Sourdough starter feeding amounts for a ratio"))
def feed_sourdough_starter(
    ratio: str = RATIO_FIELD,
    kept_starter: float | None = Field(None, gt=0, le=MAX_WEIGHT, allow_inf_nan=False,
                                       description="Starter you keep in the jar before feeding (the rest is discard)"),
    target_total: float | None = Field(None, gt=0, le=MAX_WEIGHT, allow_inf_nan=False,
                                       description="Or: how much fed starter you want; gives what to keep"),
    unit: Unit = Field("g", description="Unit of the weights, in and out"),
) -> FeedResult:
    """How much flour and water to feed a sourdough starter at a feeding ratio starter : flour : water by weight
    (1:1:1, 1:2:2, 1:5:5, 1:10:10), from the starter you keep (keep 20 g at 1:2:2 → 40 g flour + 40 g water), or how
    much to keep for a wanted amount of fed starter. Gives the starter hydration the feed keeps and a typical time to
    peak in a warm kitchen from King Arthur Baking's side-by-side test: about 4–6 h at 1:1:1, 8 h at 1:2:2, 12 h at
    1:4:4 and bigger."""
    g = s.GRAMS_PER[unit]
    r = _ratio(ratio)
    if (kept_starter is None) == (target_total is None):
        raise ToolError("Give one of kept_starter (what stays in the jar) or target_total (fed starter you want).")
    kept = kept_starter * g if kept_starter is not None else target_total * g * r.starter / (r.starter + r.flour + r.water)
    flour, water, total = s.feed_amounts(kept, r)
    return FeedResult(
        unit=unit, ratio=r.label, kept_starter=_round(kept / g), flour=_round(flour / g), water=_round(water / g),
        total=_round(total / g), starter_hydration_percent=round(r.hydration, 1),
        peaks_in_about_hours=round(s.guess_peak_minutes(r) / 60, 2),
        note="Peak times are King Arthur Baking's for a warm kitchen (about 26 °C / 78 °F) and assume an active "
             "starter; a cold kitchen or a starter from the fridge takes longer. Your own starter's logged peaks "
             "beat any table.",
        more=app_links("feed"),
    )


class BuildOut(BaseModel):
    build: int
    starter: float = Field(description="Ripe starter for build 1; for later builds, all of the build before")
    flour: float
    water: float
    total: float
    ripe_in_about_hours: float


class LevainResult(BaseModel):
    unit: str
    ratio: str = Field(description="The ratio used, water set for the starter hydration when given")
    levain_needed: float
    extra: float
    ripe_starter: float = Field(description="Ripe starter to start the first build with")
    flour: float = Field(description="Flour across all builds")
    water: float = Field(description="Water across all builds")
    levain_total: float
    builds: list[BuildOut]
    warnings: list[str]
    method: str
    more: AppLinks


@server.tool(title="Levain build: starter, flour and water to mix ahead", annotations=_ro("Levain build: starter, flour and water to mix ahead"))
def build_levain(
    levain_needed: float = Field(gt=0, le=MAX_WEIGHT, allow_inf_nan=False,
                                 description="Levain (ripe starter) the recipe calls for, in unit"),
    ratio: str = RATIO_FIELD,
    extra: float = Field(10, ge=0, le=MAX_WEIGHT, allow_inf_nan=False,
                         description="A little more for what sticks to the jar, in unit (the app's default 10 g)"),
    builds: int = Field(1, ge=1, le=3, description="Feeds to build it in: each feeds everything the one before "
                                                   "made, so nothing is left over (2–3 builds from a little starter)"),
    starter_hydration_percent: float | None = Field(
        None, ge=0, le=1000, allow_inf_nan=False,
        description="The formula's starter hydration: the ratio's water is set for it, e.g. 1:5:5 at 50 % → 1:5:2.5. "
                    "Leave empty to use the ratio as given"),
    unit: Unit = Field("g", description="Unit of the weights, in and out"),
) -> LevainResult:
    """How much ripe sourdough starter, flour and water to mix ahead of time to build the levain a bread recipe needs
    (plus a little extra for the jar), at a feeding ratio starter : flour : water (1:1:1, 1:2:2, 1:5:5, 1:10:10) and in
    one to three builds where each build feeds everything the one before made, so no starter is left over (The Fresh
    Loaf: 6 g starter + 11 + 11, then + 22 + 22, then + 44 + 44 for 160 g). First seed = (needed + extra) ÷
    ((s + f + w) ÷ s) ^ builds. The ratio's water can be set to keep a stiff (50 %) or wet starter's hydration, and
    each build comes with a typical time to peak in a warm kitchen (King Arthur Baking)."""
    g = s.GRAMS_PER[unit]
    r = _ratio(ratio)
    if starter_hydration_percent is not None:
        r = r.at_hydration(starter_hydration_percent)
    stages = s.levain_builds(levain_needed * g, extra * g, r, builds)
    ripe = round(s.guess_peak_minutes(r) / 60, 2)
    warnings = []
    if stages[0].seed < s.SMALL_SEED:
        warnings.append("Less than 5 g of starter is hard to weigh: pick a smaller ratio or fewer builds.")
    return LevainResult(
        unit=unit, ratio=r.label, levain_needed=_round(levain_needed), extra=_round(extra),
        ripe_starter=_round(stages[0].seed / g),
        flour=_round(sum(b.flour for b in stages) / g), water=_round(sum(b.water for b in stages) / g),
        levain_total=_round(stages[-1].total / g),
        builds=[BuildOut(build=k + 1, starter=_round(b.seed / g), flour=_round(b.flour / g), water=_round(b.water / g),
                         total=_round(b.total / g), ripe_in_about_hours=ripe) for k, b in enumerate(stages)],
        warnings=warnings,
        method="Each build multiplies the jar by (starter + flour + water) ÷ starter; mix the next build once the "
               "jar has peaked. Peak times: King Arthur Baking, warm kitchen (about 26 °C / 78 °F).",
        more=app_links("levain"),
    )


class WaterTempResult(BaseModel):
    unit: str
    water_temperature: float
    desired_dough_temperature: float
    warnings: list[str]
    method: str
    more: AppLinks


TEMP = dict(ge=-60, le=250, allow_inf_nan=False)


@server.tool(title="Water temperature for a desired dough temperature (DDT)", annotations=_ro("Water temperature for a desired dough temperature (DDT)"))
def calculate_dough_water_temperature(
    desired_dough_temperature: float | None = Field(None, **TEMP,
                                                    description="Target dough temperature after mixing; 25 °C / "
                                                                "77 °F if empty (mostly white flour, 24–25 °C)"),
    room_temperature: float = Field(**TEMP, description="Kitchen temperature"),
    flour_temperature: float | None = Field(None, **TEMP, description="Defaults to the room temperature"),
    levain_temperature: float | None = Field(None, **TEMP,
                                             description="Starter or levain; defaults to the room temperature "
                                                         "(give it when the levain comes from the fridge)"),
    friction_factor: float = Field(0, ge=0, le=60, allow_inf_nan=False,
                                   description="Warming from the mixer, in degrees of the unit: 0 by hand; a stand "
                                               "mixer adds about 11–22 °C (20–40 °F)"),
    unit: Literal["C", "F"] = Field("C", description="Celsius or Fahrenheit, in and out"),
) -> WaterTempResult:
    """What temperature the water should be so a mixed sourdough dough lands on the desired dough temperature (DDT),
    the number that makes bulk fermentation take the time a recipe expects. Water = DDT × 4 − (levain + flour + room
    + friction factor), the desired-dough-temperature formula for a dough with a levain as The Perfect Loaf gives it;
    friction is 0 when mixing by hand. Works in °C or °F and warns when the water would have to be colder than tap
    water or hotter than is safe for the yeast."""
    to_c = (lambda t: t) if unit == "C" else s.f_to_c
    from_c = (lambda t: t) if unit == "C" else s.c_to_f
    ddt = s.DEFAULT_DDT_C if desired_dough_temperature is None else to_c(desired_dough_temperature)
    friction_c = friction_factor if unit == "C" else friction_factor * 5 / 9
    water = s.mixing_water_c(ddt=ddt, room=to_c(room_temperature),
                             flour=None if flour_temperature is None else to_c(flour_temperature),
                             levain=None if levain_temperature is None else to_c(levain_temperature),
                             friction=friction_c)
    warnings = []
    if water < s.COLDEST_WATER_C:
        warnings.append("Colder than tap water gets: use ice water and chill the flour, or mix and let the dough cool "
                        "a little.")
    if water > s.WARMEST_WATER_C:
        warnings.append(f"Keep the water at {from_c(s.WARMEST_WATER_C):.0f} °{unit} at most and let the dough rise "
                        "somewhere warm instead.")
    return WaterTempResult(
        unit=unit, water_temperature=round(from_c(water), 1), desired_dough_temperature=round(from_c(ddt), 1),
        warnings=warnings,
        method="The Perfect Loaf, 'The Importance of Dough Temperature in Baking': water = DDT × 4 − (levain + flour "
               "+ room + friction). Measure the dough after mixing and adjust next time.",
        more=app_links("water_temp"),
    )


# Plain-text routes next to /mcp: the OpenAI domain check and a health check for the proxy and uptime monitors.
from starlette.requests import Request
from starlette.responses import PlainTextResponse


@server.custom_route("/.well-known/openai-apps-challenge", methods=["GET"])
async def openai_apps_challenge(request: Request) -> PlainTextResponse:
    token = os.environ.get("OPENAI_APPS_CHALLENGE", "").strip()
    return PlainTextResponse(token, status_code=200 if token else 404)


@server.custom_route("/health", methods=["GET"])
async def health(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def build_app():
    """PUBLIC_HOST (e.g. mcp.zhukovskyi.space) is the Host the proxy passes; other hosts are refused (DNS rebinding
    protection). Without it only localhost works."""
    from mcp.server.transport_security import TransportSecuritySettings

    port = os.environ.get("PORT", "8000")
    hosts = ["127.0.0.1", f"127.0.0.1:{port}", "localhost", f"localhost:{port}"]
    origins = ["https://chatgpt.com", "https://chat.openai.com", "https://platform.openai.com", "https://claude.ai"]
    origins += [o.strip() for o in os.environ.get("EXTRA_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    public = os.environ.get("PUBLIC_HOST", "").strip()
    if public:
        hosts.append(public)
        origins.append(f"https://{public}")
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)
    app = server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security,
                                     host=os.environ.get("HOST", "127.0.0.1"),
                                     streamable_http_path=os.environ.get("MCP_PATH", "/mcp"))
    return NoStreamOnGet(app)  # .app is the inner Starlette app; the multi-server host starts its lifespan


class NoStreamOnGet:
    """Stateless JSON server: GET on the MCP path answers 405 at once instead of holding an event stream open."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"].rstrip("/").endswith("/mcp"):
            await PlainTextResponse("MCP endpoint: send JSON-RPC with POST.", status_code=405,
                                    headers={"Allow": "POST"})(scope, receive, send)
            return
        await self.app(scope, receive, send)


def main():
    if "--stdio" in sys.argv:
        server.run("stdio")
    else:
        import uvicorn

        uvicorn.run(build_app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")),
                    proxy_headers=True, forwarded_allow_ips="127.0.0.1", access_log=True)
