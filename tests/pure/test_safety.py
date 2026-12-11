import json

from shared import company_config, safety


def _tool(company, name):
    return next(t for t in safety.build_tools(company) if t.info.name == name)


def test_both_tools_are_built():
    company = company_config.load("harborview")
    assert {t.info.name for t in safety.build_tools(company)} == {"report_safety_concern", "report_red_flag"}


def test_schema_lists_only_enabled_ids_and_carries_the_examples():
    company = company_config.load("harborview")
    schema = safety._schema("x", "intro", "category_id", [c for c in company.offboarding if c.enabled])
    enum = schema["parameters"]["properties"]["category_id"]["enum"]
    assert enum == [c.id for c in company.offboarding if c.enabled]
    assert "I fell and hurt myself" in schema["description"]  # a not_example reaches the model


def test_a_disabled_category_is_left_out(config_copy, edit_json):
    path = config_copy / "companies" / "harborview" / "offboarding.json"

    def disable(data):
        for category in data["categories"]:
            if category["id"] == "abuse_assault":
                category["enabled"] = False

    edit_json(path, disable)
    company = company_config.load("harborview")
    schema = safety._schema("x", "intro", "category_id", [c for c in company.offboarding if c.enabled])
    assert "abuse_assault" not in json.dumps(schema)