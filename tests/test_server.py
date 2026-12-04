"""Control values from the Levain app's own tests (test/bakers_math_test.dart, test/forum_2026_11_22_test.dart,
test/ideas28_qa_leftovers_test.dart, test/schedule_test.dart) and King Arthur Baking's worked examples, through the
MCP client the way ChatGPT or Claude would call the tools.  Run: python -m unittest discover tests"""
import asyncio
import unittest

from levain_mcp import core as s


def call(tool, args):
    from mcp import Client

    from levain_mcp import server

    async def run():
        async with Client(server.server) as client:
            return await client.call_tool(tool, args)

    r = asyncio.run(run())
    return (not r.is_error, r.structured_content if not r.is_error else r.content[0].text)


class Core(unittest.TestCase):
    def test_by_flour(self):
        # bakers_math_test: 1000 g flour, 75 %, 20 % starter, 2 % salt → 750 / 200 / 20, 1970 g, true 77.27 %.
        a = s.compute(s.Formula(by_flour=True, flour=1000))
        self.assertAlmostEqual(a.water, 750, places=9)
        self.assertAlmostEqual(a.starter, 200, places=9)
        self.assertAlmostEqual(a.total, 1970, places=9)
        self.assertAlmostEqual(a.true_hydration, 77.2727, places=3)

    def test_count_starter_by_dough_weight(self):
        # bakers_math_test: 2 × 950 g at 25 % starter, starter counted → totals 1900 g at exactly 75 %.
        a = s.compute(s.Formula(loaves=2, loaf_weight=950, count_starter=True, starter=25))
        self.assertAlmostEqual(a.total, 1900, places=9)
        self.assertAlmostEqual(a.true_hydration, 75, places=9)

    def test_wet_starter_low_hydration(self):
        # bakers_math_test: 500 g flour, 40 %, 100 % starter at 200 %, counted → no water, 66.667 g extra, 50 % true.
        a = s.compute(s.Formula(by_flour=True, flour=500, hydration=40, starter=100, starter_hydration=200, salt=0,
                                count_starter=True))
        self.assertTrue(a.water_negative)
        self.assertEqual(a.water, 0)
        self.assertAlmostEqual(a.extra_water, 66.667, places=3)
        self.assertAlmostEqual(a.true_hydration, 50, places=9)

    def test_levain_three_builds(self):
        # forum_2026_11_22_test (The Fresh Loaf node 80254): 160 g in three 1:1:1 builds starts from 160 / 27 g.
        b = s.levain_builds(160, 0, s.FeedRatio(1, 1, 1), 3)
        self.assertAlmostEqual(b[0].seed, 160 / 27, places=9)
        self.assertAlmostEqual(b[1].seed, b[0].total, places=9)
        self.assertAlmostEqual(b[2].total, 160, places=9)
        self.assertEqual(len(s.levain_builds(100, 10, s.FeedRatio(1, 1, 1), 9)), 3)

    def test_peak_and_ratio(self):
        # schedule_test: guessPeak 1:1:1 5 h, 1:2:2 8 h, 1:3:3 10 h, 1:4:4 and 1:10:10 12 h.
        for r, h in (((1, 1, 1), 5), ((1, 2, 2), 8), ((1, 3, 3), 10), ((1, 4, 4), 12), ((1, 10, 10), 12)):
            self.assertEqual(s.guess_peak_minutes(s.FeedRatio(*r)), h * 60, r)
        # ideas28_qa_leftovers_test: 1:5:5 at 50 % is 1:5:2.5; FeedRatio label 1:1:0.5.
        self.assertEqual(s.FeedRatio(1, 5, 5).at_hydration(50).label, "1:5:2.5")
        self.assertEqual(s.FeedRatio(1, 1, 0.5).hydration, 50)

    def test_water_temp(self):
        # ideas28_qa_leftovers_test: 25 °C dough, 22 °C kitchen → 34 °C; levain 10, friction 11 → 100 − 65.
        self.assertEqual(s.mixing_water_c(ddt=25, room=22), 34)
        self.assertEqual(s.mixing_water_c(ddt=25, room=22, levain=10, friction=11), 100 - 10 - 22 - 22 - 11)


class Tools(unittest.TestCase):
    def test_one_900g_loaf(self):
        # bakers_math_test 'by dough weight: one 900 g loaf': 900 / 1.97 = 456.853 g flour, 342.64 water, 91.37 starter.
        ok, r = call("calculate_sourdough_dough", {"loaves": 1, "loaf_weight": 900})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["flour"], 456.9, delta=0.05)
        self.assertAlmostEqual(r["water"], 342.6, delta=0.05)
        self.assertAlmostEqual(r["starter"], 91.37, delta=0.01)
        self.assertAlmostEqual(r["salt"], 9.14, delta=0.01)
        self.assertAlmostEqual(r["total_dough"], 900, delta=0.05)
        self.assertIn("utm_source=mcp", r["more"]["web_calculator"])

    def test_site_quick_answer_and_ounces(self):
        # Site page quick answer: 500 g flour at 75 %, 20 %, 2 % → 375 / 100 / 10 g, 985 g, true hydration 77.3 %.
        ok, r = call("calculate_sourdough_dough", {"size_by": "flour_weight", "flour_weight": 500})
        self.assertTrue(ok, r)
        self.assertEqual((r["water"], r["starter"], r["salt"], r["total_dough"]), (375, 100, 10, 985))
        self.assertEqual(r["true_hydration_percent"], 77.3)
        ok, r = call("calculate_sourdough_dough", {"size_by": "flour_weight", "flour_weight": 16, "unit": "oz"})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["water"], 12, delta=0.01)

    def test_blend_add_ins_and_wet_starter_warning(self):
        # bakers_math_test: bread + 20 % whole wheat + 10 % rye → 700 / 200 / 100 g; 10 % seeds → 2070 g.
        ok, r = call("calculate_sourdough_dough", {
            "size_by": "flour_weight", "flour_weight": 1000,
            "flours": [{"name": "Bread", "percent": 0}, {"name": "Whole wheat", "percent": 20},
                       {"name": "Rye", "percent": 10}],
            "add_ins": [{"name": "Seeds", "percent": 10}]})
        self.assertTrue(ok, r)
        self.assertEqual([f["weight"] for f in r["flours"]], [700, 200, 100])
        self.assertEqual(r["total_dough"], 2070)
        ok, r = call("calculate_sourdough_dough", {
            "size_by": "flour_weight", "flour_weight": 500, "hydration_percent": 40, "starter_percent": 100,
            "starter_hydration_percent": 200, "salt_percent": 0, "count_starter_in_hydration": True})
        self.assertTrue(ok, r)
        self.assertEqual(r["water"], 0)
        self.assertTrue(r["warnings"])

    def test_king_arthur_150_lb(self):
        # King Arthur Baking, Baker's percentage: French bread 100/65/2/1.25 % resized to 150 lb → 89.15 lb flour.
        ok, r = call("scale_bread_recipe", {
            "flours": [{"name": "Bread flour", "weight": 100}], "water": 65, "salt": 2,
            "add_ins": [{"name": "Yeast", "weight": 1.25}], "unit": "lb", "target_dough_weight": 150})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["scaled"]["flour"], 89.15, delta=0.005)
        self.assertAlmostEqual(r["scaled"]["water"], 57.95, delta=0.005)
        self.assertEqual(r["percentages"]["hydration_percent"], 65)

    def test_king_arthur_poolish_overall(self):
        # King Arthur Baking: 40.12 lb flour, 19.32 water, 1.19 salt, poolish 38.64 → 65 % overall, 2 % salt.
        ok, r = call("scale_bread_recipe", {
            "flours": [{"weight": 40.12}], "water": 19.32, "starter": 38.64, "salt": 1.19, "unit": "lb",
            "scale_factor": 2})
        self.assertTrue(ok, r)
        p = r["percentages"]
        self.assertAlmostEqual(p["true_hydration_percent"], 65, delta=0.05)
        self.assertAlmostEqual(p["overall_salt_percent"], 2, delta=0.01)
        self.assertAlmostEqual(r["scaled"]["starter_flour"], 38.64, delta=0.01)

    def test_feed_starter(self):
        # bakers_math_test 'keep 20 g at 1:5:5' → 100 g flour, 100 g water, 220 g.
        ok, r = call("feed_sourdough_starter", {"ratio": "1:5:5", "kept_starter": 20})
        self.assertTrue(ok, r)
        self.assertEqual((r["flour"], r["water"], r["total"]), (100, 100, 220))
        self.assertEqual(r["peaks_in_about_hours"], 12)
        ok, r = call("feed_sourdough_starter", {"ratio": "1:2:2", "target_total": 150})
        self.assertTrue(ok, r)
        self.assertEqual(r["kept_starter"], 30)

    def test_build_levain(self):
        # bakers_math_test: 200 g + 10 g extra at 1:2:2 → 42 g starter, 84 g flour, 84 g water.
        ok, r = call("build_levain", {"levain_needed": 200, "ratio": "1:2:2"})
        self.assertTrue(ok, r)
        self.assertEqual((r["ripe_starter"], r["flour"], r["water"], r["levain_total"]), (42, 84, 84, 210))
        # ideas28 #81: a 50 % starter keeps 50 %: 1:5:5 → 1:5:2.5; three 1:10:10 builds start under 5 g → warning.
        ok, r = call("build_levain", {"levain_needed": 100, "ratio": "1:5:5", "starter_hydration_percent": 50})
        self.assertTrue(ok, r)
        self.assertEqual(r["ratio"], "1:5:2.5")
        ok, r = call("build_levain", {"levain_needed": 160, "extra": 0, "ratio": "1:10:10", "builds": 3})
        self.assertTrue(ok, r)
        self.assertEqual(len(r["builds"]), 3)
        self.assertTrue(r["warnings"])

    def test_water_temperature(self):
        # ideas28_qa_leftovers_test: 77 °F dough, 72 °F kitchen → 92 °F; 25 °C / 22 °C → 34 °C.
        ok, r = call("calculate_dough_water_temperature", {"desired_dough_temperature": 77, "room_temperature": 72,
                                                           "unit": "F"})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["water_temperature"], 92, delta=0.05)
        ok, r = call("calculate_dough_water_temperature", {"room_temperature": 22})
        self.assertTrue(ok, r)
        self.assertEqual(r["water_temperature"], 34)
        ok, r = call("calculate_dough_water_temperature", {"room_temperature": 30, "friction_factor": 20})
        self.assertTrue(ok, r)
        self.assertTrue(r["warnings"])

    def test_limits(self):
        for tool, args in (
            ("calculate_sourdough_dough", {"loaf_weight": float("inf")}),
            ("calculate_sourdough_dough", {"loaf_weight": float("nan")}),
            ("calculate_sourdough_dough", {"loaves": 10 ** 9}),
            ("calculate_sourdough_dough", {"hydration_percent": 1e9}),
            ("calculate_sourdough_dough", {"add_ins": [{"percent": 1}] * 11}),
            ("scale_bread_recipe", {"flours": [], "water": 1}),
            ("scale_bread_recipe", {"flours": [{"weight": 1e12}], "water": 1}),
            ("feed_sourdough_starter", {"ratio": "1:inf:5", "kept_starter": 20}),
            ("feed_sourdough_starter", {"ratio": "", "kept_starter": 20}),
            ("build_levain", {"levain_needed": 0}),
            ("calculate_dough_water_temperature", {"room_temperature": float("nan")}),
        ):
            ok, _ = call(tool, args)
            self.assertFalse(ok, (tool, args))
        ok, msg = call("feed_sourdough_starter", {"ratio": "1:2:2"})
        self.assertFalse(ok)
        self.assertIn("kept_starter", msg)  # the reason reaches the model, not just "Error executing tool"
        ok, msg = call("scale_bread_recipe", {"flours": [{"weight": 1}], "water": 1e5})
        self.assertFalse(ok)
        self.assertIn("ten times", msg)


if __name__ == "__main__":
    unittest.main()
