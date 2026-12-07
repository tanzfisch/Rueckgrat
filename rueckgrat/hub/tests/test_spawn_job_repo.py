"""#263 a git repository named in the message makes spawn_job mandatory, so it outranks fetch_url (a link otherwise
forces fetch_url). a plain article URL still goes to fetch_url. run from rueckgrat/hub (pytest.ini). no network, no
docker, no model calls.
"""
import pytest

# sandbox_volume and a tool first: importing the agent jobs first hits a circular import of the tools package
from app.utils import sandbox_volume  # noqa: F401
from app.tools.share_file_tool import ShareFileTool  # noqa: F401 (import order)
from app.tools.spawn_agent_job_tool import SpawnAgentJobTool
from app.tools.fetch_url_tool import FetchUrlTool
from app.tools.tool_registry import ToolRegistry

MARTIN = ("Let's work together in on the GitHub project github.com/tanzfisch/Rueckgrat\n"
          "First list the tools a job's worker has and where they are registered. Like this you can figure out where to find what.")


def bands(prompt):
    """(mandatory, recommended) of spawn_job and fetch_url for prompt, from their text scores and ToolRegistry.bands"""
    scores = {"spawn_job": SpawnAgentJobTool.text_score(prompt), "fetch_url": FetchUrlTool.text_score(prompt)}
    mandatory, recommended = [], []
    for name, score in scores.items():
        low, high = (SpawnAgentJobTool if name == "spawn_job" else FetchUrlTool).thresholds or (0.55, 0.9)
        if score >= high:
            mandatory.append(name)
        elif score >= low:
            recommended.append(name)
    return ToolRegistry(None, None, None).bands(mandatory, recommended)


@pytest.mark.parametrize("prompt", [
    MARTIN,
    "work on https://github.com/tanzfisch/Rueckgrat",
    "clone https://github.com/tanzfisch/Rueckgrat.git",
    "continue https://gitlab.com/owner/name",
    "the project at https://codeberg.org/owner/name/",
    "git clone git@github.com:tanzfisch/Rueckgrat.git",
    "use https://git.example.com/group/repo.git",
])
def test_a_git_repository_makes_spawn_job_outrank_fetch_url(prompt):
    assert SpawnAgentJobTool.text_score(prompt) >= SpawnAgentJobTool.thresholds[1]
    mandatory, recommended = bands(prompt)
    assert mandatory == ["spawn_job"] and "fetch_url" not in mandatory + recommended


@pytest.mark.parametrize("prompt", [
    "read this page https://example.com/article",
    "summarize https://www.nzherald.co.nz/nz/news/article.cfm?c_id=1",
    "what does https://github.com/tanzfisch/Rueckgrat/blob/master/README.md say",
])
def test_a_plain_article_url_still_goes_to_fetch_url(prompt):
    assert FetchUrlTool.text_score(prompt) == 1.0
    assert SpawnAgentJobTool.text_score(prompt) < SpawnAgentJobTool.thresholds[0]
    mandatory, recommended = bands(prompt)
    assert "fetch_url" in mandatory and "spawn_job" not in mandatory + recommended
