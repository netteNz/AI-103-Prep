import pytest
from shared.config import ConfigError, load_settings

EP = "https://myres.services.ai.azure.com/api/projects/myproj"


def test_defaults_and_account():
    s = load_settings({"AZURE_AI_PROJECT_ENDPOINT": EP}, dotenv=False)
    assert s.account == "myres"
    assert s.model_default == "gpt-5.4-mini"
    assert s.model_router == "model-router"


def test_trailing_slash_stripped_and_overrides():
    s = load_settings({"AZURE_AI_PROJECT_ENDPOINT": EP + "/", "WEEK1_MODEL_JUDGE": "judge-x"}, dotenv=False)
    assert s.project_endpoint == EP
    assert s.model_judge == "judge-x"


def test_missing_endpoint():
    with pytest.raises(ConfigError, match="not set"):
        load_settings({}, dotenv=False)


@pytest.mark.parametrize(
    "bad",
    [
        "https://myres.openai.azure.com/",  # resource endpoint, not a project endpoint
        "https://myres.services.ai.azure.com/",  # missing /api/projects/<name>
        "http://myres.services.ai.azure.com/api/projects/p",  # not TLS
        "https://<resource>.services.ai.azure.com/api/projects/<project>",  # .env.example placeholder
    ],
)
def test_malformed_endpoint(bad):
    with pytest.raises(ConfigError):
        load_settings({"AZURE_AI_PROJECT_ENDPOINT": bad}, dotenv=False)


def test_placeholder_model_rejected():
    with pytest.raises(ConfigError, match="placeholder"):
        load_settings({"AZURE_AI_PROJECT_ENDPOINT": EP, "WEEK1_MODEL_DEFAULT": "<small-model-deployment>"}, dotenv=False)
