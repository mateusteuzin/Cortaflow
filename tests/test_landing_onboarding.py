import unittest
from pathlib import Path


STATIC = Path(__file__).parents[1] / "app" / "static"


class LandingOnboardingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STATIC / "landing.html").read_text(encoding="utf-8")
        cls.script = (STATIC / "landing.js").read_text(encoding="utf-8")

    def test_onboarding_starts_with_team_size_and_keeps_plan_hidden_field(self):
        self.assertIn('id="team-size-picker"', self.html)
        self.assertIn('value="solo"', self.html)
        self.assertIn('value="duo"', self.html)
        self.assertIn('value="team"', self.html)
        self.assertIn('id="register-plan" type="hidden" name="plano"', self.html)

    def test_recommendation_maps_team_size_to_existing_plan_rules(self):
        self.assertIn("const teamPlanRules = { solo: 'essencial', duo: 'profissional', team: 'premium' }", self.script)
        self.assertIn('function recommendedPlanForTeam(teamSize)', self.script)
        self.assertIn('function planIsCompatible(plan, teamSize)', self.script)

    def test_plan_switch_cannot_select_a_plan_below_team_capacity(self):
        self.assertIn("if (!planIsCompatible(input.value, teamSize))", self.script)
        self.assertIn("Este plano não comporta o tamanho informado da sua equipe.", self.script)

    def test_tour_replaces_gallery_and_keeps_five_product_areas(self):
        self.assertIn('id="tour-film"', self.html)
        self.assertIn('preload="none"', self.html)
        self.assertNotIn('assets/showcase/', self.html)
        self.assertIn('id="tour-panel"', self.html)
        self.assertEqual(self.html.count('kind="captions"'), 2)
        for ext in ('tour.mp4', 'tour.vtt', 'poster.webp', 'social.png',
                    'painel.mp4', 'painel.vtt', 'painel.webp'):
            path = f'assets/fluxo-{ext}'
            self.assertIn(path, self.html)
            self.assertTrue((STATIC / path).is_file())
        for area in ('Agenda', 'Equipe', 'Clientes', 'Financeiro', 'Insights'):
            self.assertIn(f'<h3>{area}</h3>', self.html)


if __name__ == "__main__":
    unittest.main()
