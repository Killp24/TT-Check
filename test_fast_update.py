import unittest
from datetime import datetime, timezone

from fast_update import (
    blend_official, blend_schedule, finished_from_page, finished_from_tournament,
    parse_sets, parse_tournament_card, result_row, tournament_title,
)


class ScoreTests(unittest.TestCase):
    def test_slash_colon_and_dash(self):
        self.assertEqual(parse_sets("3/1"), (3, 1))
        self.assertEqual(parse_sets("2/3"), (2, 3))
        self.assertEqual(parse_sets("0/3"), (0, 3))
        self.assertEqual(parse_sets("3:2"), (3, 2))
        self.assertEqual(parse_sets("3-0"), (3, 0))
        self.assertEqual(parse_sets(" 3 / 1 "), (3, 1))

    def test_set_score_before_point_scores(self):
        # New tournament pages nest point scores after the set score.
        self.assertEqual(parse_sets("3:011:4,12:10,11:6"), (3, 0))
        self.assertEqual(parse_sets("2:38:11,11:5,3:11,11:9,7:11"), (2, 3))
        self.assertEqual(parse_sets("3:111:3,11:9,9:11,11:7"), (3, 1))

    def test_unfinished_scores_are_ignored(self):
        self.assertIsNone(parse_sets(""))
        self.assertIsNone(parse_sets("1/2"))
        self.assertIsNone(parse_sets("2/2"))
        self.assertIsNone(parse_sets("3/3"))
        self.assertIsNone(parse_sets("walkover"))
        self.assertIsNone(parse_sets("–"))

    def test_page_row_names_the_winner(self):
        page = """
        <table><tr><td>05:00</td><td>1 vs 6</td><td>Kolodziej, Krystian</td><td>Wisniewski, Karol</td><td>2/3</td></tr>
        <tr><td>05:25</td><td>2 vs 5</td><td>Szurlej, Kacper</td><td>Kostal, Daniel</td><td>0/3</td></tr>
        <tr><td>06:10</td><td>1 vs 2</td><td>Kolodziej, Krystian</td><td>Szurlej, Kacper</td><td>1/2</td></tr>
        </table>
        """
        canon = {
            "kolodziej krystian": "Kolodziej Krystian",
            "wisniewski karol": "Wisniewski Karol",
            "szurlej kacper": "Szurlej Kacper",
            "kostal daniel": "Kostal Daniel",
        }
        day = datetime(2026, 10, 4).date()
        rows = finished_from_page(page, day, canon)
        self.assertEqual(len(rows), 3)
        self.assertIsNone(rows[2][4])
        self.assertEqual(result_row(rows[0][0], rows[0][2], rows[0][3], rows[0][4]),
                         "2026-10-04 | Wisniewski Karol | Kolodziej Krystian | 3-2 |  |  | ")
        self.assertEqual(result_row(rows[1][0], rows[1][2], rows[1][3], rows[1][4]),
                         "2026-10-04 | Kostal Daniel | Szurlej Kacper | 3-0 |  |  | ")

    def test_night_page_after_midnight_is_the_next_morning(self):
        page = """
        <table>
        <tr><td>01:30</td><td>1 vs 2</td><td>Durda, Michal</td><td>Sikon, Mateusz</td><td>3/1</td></tr>
        <tr><td>03:30</td><td>2 vs 3</td><td>Sawicki, Grzegorz</td><td>Badura, Jaroslaw</td><td>0/3</td></tr>
        </table>
        """
        canon = {
            "durda michal": "Durda Michal",
            "sikon mateusz": "Sikon Mateusz",
            "sawicki grzegorz": "Sawicki Grzegorz",
            "badura jaroslaw": "Badura Jaroslaw",
        }
        day = datetime(2026, 10, 3).date()
        rows = finished_from_page(page, day, canon, night=True)
        self.assertEqual(rows[0][0].isoformat(), "2026-10-04")
        self.assertEqual(result_row(rows[1][0], rows[1][2], rows[1][3], rows[1][4]),
                         "2026-10-04 | Badura Jaroslaw | Sawicki Grzegorz | 3-0 |  |  | ")
        morning = finished_from_page(page, day, canon, night=False)
        self.assertEqual(morning[0][0].isoformat(), "2026-10-03")

    def test_modern_tournament_table(self):
        page = """
        <table>
        <tr><td>Nr</td><td>Godzina</td><td>Zawodnik 1</td><td>Wynik</td><td>Zawodnik 2</td></tr>
        <tr><td>1</td><td>11:00</td><td>Kosmal, Dawid</td><td>3:0<div>11:4, 12:10, 11:6</div></td><td>Minda, Michal</td></tr>
        <tr><td>2</td><td>11:20</td><td>Sobel, Artur</td><td>–</td><td>Mleczko, Bartlomiej</td></tr>
        </table>
        """
        canon = {
            "kosmal dawid": "Kosmal Dawid",
            "minda michal": "Minda Michal",
            "sobel artur": "Sobel Artur",
            "mleczko bartlomiej": "Mleczko Bartlomiej",
        }
        day = datetime(2026, 12, 18).date()
        rows = finished_from_tournament(page, day, canon)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][0].isoformat(), "2026-12-18")
        self.assertEqual(rows[0][2:], ("Kosmal Dawid", "Minda Michal", (3, 0)))
        self.assertIsNone(rows[1][4])
        self.assertEqual(result_row(rows[0][0], rows[0][2], rows[0][3], rows[0][4]),
                         "2026-12-18 | Kosmal Dawid | Minda Michal | 3-0 |  |  | ")

    def test_tournament_card_uses_listing_date_and_modern_url(self):
        art = """
        <div class="meta"><span class="chip">New Tournament</span><span class="chip">HSC</span></div>
        <div class="date">2026-12-19 · 23:00</div>
        <h3>7412. Result 19.12.2026 - night tournament HSC</h3>
        <div class="actions"><a class="primary" href="https://www.tt-series.com/tournaments/?ttes_tournament=958">Tournament Details</a></div>
        """
        url, day, slug = parse_tournament_card(art)
        self.assertEqual(url, "https://www.tt-series.com/tournaments/?ttes_tournament=958")
        self.assertEqual(day.isoformat(), "2026-12-19")
        self.assertEqual(slug, "night tournament HSC")

    def test_tournament_card_strips_date_filter_from_href(self):
        art = """
        <div class="date">2026-12-18 · 05:00</div>
        <h3>7381. Result 18.12.2026 - morning tournament HSC</h3>
        <a class="primary" href="https://www.tt-series.com/tournaments/?ttes_tournament=935&#038;ttes_mod_date=2026-12-18">Tournament Details</a>
        """
        url, day, slug = parse_tournament_card(art)
        self.assertEqual(url, "https://www.tt-series.com/tournaments/?ttes_tournament=935")
        self.assertEqual(day.isoformat(), "2026-12-18")
        self.assertEqual(slug, "morning tournament HSC")

    def test_tournament_card_prefers_venue_chip_over_h3(self):
        art = """
        <div class="meta"><span class="chip">New Tournament</span><span class="chip">HSC2</span></div>
        <div class="date">2026-12-18 · 11:00</div>
        <h3>7383. Result 18.12.2026 - afternoon tournament HSC</h3>
        <a class="primary" href="https://www.tt-series.com/tournaments/?ttes_tournament=931">Tournament Details</a>
        """
        url, day, slug = parse_tournament_card(art)
        self.assertEqual(slug, "afternoon tournament HSC2")
        self.assertEqual(day.isoformat(), "2026-12-18")
        self.assertIn("931", url)

    def test_tournament_title_keeps_session_from_listing(self):
        page = "<h1>Tournaments</h1><h2>HSC – Turniej · 05:00</h2>"
        self.assertEqual(tournament_title(page, "morning tournament HSC"), "morning tournament HSC")
        self.assertEqual(tournament_title(page, "HSC"), "HSC")


class BlendTests(unittest.TestCase):
    def test_repeat_score_same_day_is_kept(self):
        old = "\n".join([
            "# Official results collected from tt-series.com (updated automatically)",
            "# updated 2026-10-04T05:25Z",
            "# date | winner | loser | score | winner's match # that day | loser's match # that day | winner's Elo change",
            "2026-10-04 | A | B | 3-1 | 1 | 1 | +8",
        ]) + "\n"
        incoming = "\n".join([
            "# Official results collected from tt-series.com (updated automatically)",
            "2026-10-04 | A | B | 3-1 |  |  | ",
            "2026-10-04 | A | B | 3-1 |  |  | ",
        ]) + "\n"
        out = blend_official(old, incoming, now=datetime(2026, 10, 4, 9, 40, tzinfo=timezone.utc))
        rows = [line for line in out.splitlines() if line.startswith("2026-10-04")]
        self.assertEqual(len(rows), 2)
        self.assertIn("+8", rows[0])
        self.assertIn("# updated 2026-10-04T09:40Z", out)

    def test_richer_player_page_row_wins_over_a_plain_one(self):
        plain = "# Official results collected from tt-series.com (updated automatically)\n# updated 2026-10-04T09:00Z\n2026-10-04 | A | B | 3-0 |  |  | \n"
        rich = "# Official results collected from tt-series.com (updated automatically)\n# updated 2026-10-04T09:10Z\n2026-10-04 | A | B | 3-0 | 2 | 2 | +16\n"
        out = blend_official(plain, rich)
        self.assertIn("2026-10-04 | A | B | 3-0 | 2 | 2 | +16", out)
        self.assertEqual(sum(1 for line in out.splitlines() if line.startswith("2026-10-04")), 1)
        self.assertIn("# updated 2026-10-04T09:10Z", out)

    def test_schedule_keeps_a_filled_in_score(self):
        blank = "# Match schedule from tt-series.com, Polish time (updated automatically)\n# date | time | tournament | player 1 | player 2 | result\n2026-10-04 | 05:00 | Morning | A | B | \n"
        filled = "# Match schedule from tt-series.com, Polish time (updated automatically)\n# date | time | tournament | player 1 | player 2 | result\n2026-10-04 | 05:00 | Morning | A | B | 2:3\n"
        out = blend_schedule(blank, filled)
        self.assertIn("2026-10-04 | 05:00 | Morning | A | B | 2:3", out)
        self.assertEqual(sum(1 for line in out.splitlines() if line.startswith("2026-10-04")), 1)


class CadenceTests(unittest.TestCase):
    def test_collectors_run_every_30_minutes_on_separate_locks(self):
        def text(path):
            with open(path, encoding="utf-8") as fh:
                return fh.read()
        fast = text(".github/workflows/fast-update.yml")
        ratings = text(".github/workflows/update-ratings.yml")
        self.assertIn('8,38 * * * *', fast)
        self.assertIn('7,37 * * * *', ratings)
        self.assertNotIn("data-update", fast)
        self.assertNotIn("data-update", ratings)
        keeper = text(".github/workflows/keep-updating.yml")
        self.assertIn("Fast update (schedule)", keeper)
        self.assertIn("gh workflow run", keeper)
        self.assertIn("1500", keeper)
        self.assertIn("cancel-in-progress: true", keeper)
        page = text("index.html")
        self.assertIn("every 30 minutes", page)
        self.assertNotIn("once an hour", page)
        self.assertNotIn("next hourly update", page)
        self.assertIn("tt-check-v97", text("sw.js"))
        self.assertIn('tabs.length>=3', page)


if __name__ == "__main__":
    unittest.main()
