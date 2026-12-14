"""The capsule as handed over can be read and downloaded from the case page."""

from tests.test_codeflow import case  # noqa: F401  (fixture)


def test_the_capsule_files_can_be_read_and_downloaded(case):  # noqa: F811
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    out = client.get(f"/v1/capsules/{key}/capsule").json()
    names = {f["name"] for f in out["files"]}
    assert {"manifest.json", "result.json", "telemetry/local.csv", "telemetry/sil.csv"} <= names
    assert out["manifest"]["capsule_key"] == key and out["manifest"]["scenario"]["key"] == "cut_in"
    csv = client.get(f"/v1/capsules/{key}/capsule/telemetry/sil.csv")
    assert csv.status_code == 200 and csv.text.splitlines()[0].startswith("t")
    assert "attachment" in csv.headers["content-disposition"]
    assert client.get(f"/v1/capsules/{key}/capsule/../secrets").status_code == 404
    assert client.get(f"/v1/capsules/{key}/capsule/code.py").status_code == 404
    assert client.get("/v1/capsules/nope/capsule").status_code == 404
