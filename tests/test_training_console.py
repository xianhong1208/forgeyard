"""What the fine-tuning console reads besides the training API's first phase (1.8.1, #581, FY-TRN-080..): a
dataset's first rows for its preview, and the memory estimate a job was placed with for its page.

Expected values come from the requirement (#581: the Datasets tab previews the first rows as they will be trained,
alpaca converted to chat; the job page shows the estimate the dispatcher placed the job with), not from the code's
output.
"""

from __future__ import annotations

from forgeyard.db import TrainingJob, new_session
from sqlalchemy import select

from tests.test_training import TEN, body, chat_row, new_job, people, upload  # noqa: F401  (people: a fixture)


def test_fy_trn_080_a_datasets_first_rows_as_stored(people):  # noqa: F811
    """FY-TRN-080: the preview answers the first rows as the trainer reads them: alpaca rows as chat messages, in the
    file's order; five by default, `limit` up to 20 with `has_more`; a limit out of range answers 422."""
    c = people.opa
    alpaca = [{"instruction": f"Say {i}", "input": "", "output": f"{i}", **({"system": "Be brief."} if i == 0 else {})}
              for i in range(12)]
    d = upload(c, body(alpaca)).json()
    r = c.get(f"/api/training/datasets/{d['id']}/rows")
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["object"] == "list" and got["has_more"] is True and len(got["data"]) == 5
    assert got["data"][0] == {"messages": [{"role": "system", "content": "Be brief."},
                                           {"role": "user", "content": "Say 0"},
                                           {"role": "assistant", "content": "0"}]}
    assert [row["messages"][-1]["content"] for row in got["data"]] == ["0", "1", "2", "3", "4"]
    every = c.get(f"/api/training/datasets/{d['id']}/rows", params={"limit": 20}).json()
    assert len(every["data"]) == 12 and every["has_more"] is False
    exact = c.get(f"/api/training/datasets/{d['id']}/rows", params={"limit": 12}).json()
    assert len(exact["data"]) == 12 and exact["has_more"] is False
    for bad in (0, 21):
        assert c.get(f"/api/training/datasets/{d['id']}/rows", params={"limit": bad}).status_code == 422


def test_fy_trn_081_only_who_sees_a_dataset_reads_its_rows(people):  # noqa: F811
    """FY-TRN-081: the rows follow who sees the dataset: its maker and an admin read them; a user who does not see it
    and anyone after it was deleted get 404 dataset_not_found, as for the dataset itself."""
    d = upload(people.opa, body(TEN)).json()
    path = f"/api/training/datasets/{d['id']}/rows"
    assert people.owner.get(path).json()["data"][0] == chat_row(0)
    for other in (people.uwe, people.ola):
        r = other.get(path)
        assert r.status_code == 404 and r.json()["detail"]["code"] == "dataset_not_found"
    assert people.opa.delete(f"/api/training/datasets/{d['id']}").status_code == 200
    r = people.opa.get(path)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "dataset_not_found"


def test_fy_trn_082_a_job_answers_the_estimate_it_was_placed_with(people):  # noqa: F811
    """FY-TRN-082: a queued job that never ran answers `estimate` null; once the dispatcher placed it with an estimate
    (device, amount, parts, variant), GET, the list and cancel answer that estimate."""
    c = people.opa
    train = upload(c, body(TEN)).json()["id"]
    j = new_job(c, train).json()
    assert j["estimate"] is None
    est = {"device": "gpu", "amount": 9 * 1024**3, "variant": "cuda",
           "parts": [{"label": "Base weights", "bytes": 8 * 1024**3, "detail": "16-bit"},
                     {"label": "Overhead", "bytes": 1024**3, "detail": None}]}
    db = new_session()
    try:
        db.scalar(select(TrainingJob).where(TrainingJob.public_id == j["id"])).estimate = est
        db.commit()
    finally:
        db.close()
    assert c.get(f"/api/training/jobs/{j['id']}").json()["estimate"] == est
    assert c.get("/api/training/jobs").json()["data"][0]["estimate"] == est
    assert c.post(f"/api/training/jobs/{j['id']}/cancel").json()["estimate"] == est
