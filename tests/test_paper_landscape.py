from collections import Counter
import math
import unittest

from papertrail.paper_landscape import allocate_topics, project, sample_positions


class PaperLandscapeTests(unittest.TestCase):
    def test_topic_quotas_cover_small_groups_and_use_the_whole_budget(self):
        populations = {0: 30_000, 1: 20_000, 2: 500, 3: 3, 4: 0}
        sample = allocate_topics(populations, 5000)
        self.assertEqual(sum(sample.values()), 5000)
        self.assertEqual(sample[3], 3)
        self.assertGreater(sample[0], sample[1])
        self.assertGreater(sample[2], 8)
        self.assertTrue(all(count <= populations[topic] for topic, count in sample.items()))
        self.assertEqual(allocate_topics({0: 2, 1: 1}, 5000), {0: 2, 1: 1})

    def test_positions_cover_the_group_without_repeating_the_nearest_members(self):
        positions = sample_positions(100_000, 5000)
        self.assertEqual(len(set(positions)), 5000)
        self.assertEqual(positions[0], 10)
        self.assertEqual(positions[-1], 99990)

    def test_projection_produces_three_finite_axes_and_discloses_lower_rank(self):
        words = ["graph retrieval", "privacy security", "network routing", "quantum circuits"]
        samples = tuple(term + " research archive " + str(index) for term in words for index in range(5))
        coords, variance = project(samples)
        self.assertEqual(len(coords), 20)
        self.assertEqual(len(variance), 3)
        self.assertTrue(all(len(row) == 3 and all(math.isfinite(value) for value in row) for row in coords))
        self.assertEqual(len(Counter(coords)), 4)
        self.assertLessEqual(sum(variance), 1.00001)
        self.assertEqual(len(project(tuple(samples[:10]))[1]), 1)
        self.assertEqual(project(("equal document", "equal document")), ((), ()))
