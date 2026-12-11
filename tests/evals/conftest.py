"""Evals drive the same text-mode sessions as tests/agent, so they share its fixtures.

pytest only finds fixtures in a conftest.py at or above the test's own folder, and
tests/agent is a sibling. Importing the fixtures here makes them visible to tests/evals.
"""

from tests.agent.conftest import ended, fresh_mock_state, nine_am  # noqa: F401
