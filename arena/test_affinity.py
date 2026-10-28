import unittest
from unittest.mock import patch

from search import configure_affinity


class AffinityTests(unittest.TestCase):
    def test_existing_service_affinity_is_not_narrowed_again(self):
        with patch('search.os.sched_getaffinity', return_value=set(range(4, 24))), \
             patch('search.os.sched_setaffinity') as set_affinity:
            self.assertEqual(configure_affinity(None), list(range(4, 24)))
            set_affinity.assert_called_once_with(0, set(range(4, 24)))

    def test_unrestricted_host_reserves_desktop_cpus(self):
        with patch('search.os.sched_getaffinity', return_value=set(range(24))), \
             patch('search.os.sched_setaffinity') as set_affinity:
            self.assertEqual(configure_affinity(None), list(range(4, 24)))
            set_affinity.assert_called_once_with(0, set(range(4, 24)))


if __name__ == '__main__':
    unittest.main()
