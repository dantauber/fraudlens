"""Run the whole job on made-up data and check what comes out."""

import hashlib
import hmac
import ipaddress
import json
import shutil

import boto3
import pandas as pd
import pytest

from fraudlens.cli import main
from fraudlens.prep import write
from fraudlens.prep.config import PrepConfig, PrepError
from fraudlens.prep.features import FEATURES
from fraudlens.prep.pipeline import run
from fraudlens.prep.split import assign_split

SIZES = {"fraud": 30, "normal": 15, "unusual": 10}


@pytest.fixture(scope="module")
def output(raw_dir, tmp_path_factory):
    out = tmp_path_factory.mktemp("job") / "prepared"
    run(PrepConfig(raw_dir=raw_dir, out_dir=out), SIZES)
    return out


def read(out, path):
    return pd.read_parquet(out / path)


def all_transactions(out):
    files = sorted((out / "transactions").glob("month=*/data.parquet"))
    return pd.concat([pd.read_parquet(f, partitioning=None) for f in files], ignore_index=True)


def test_no_private_details_in_the_output(output, card_numbers):
    text = ""
    for path in write.output_files(output):
        if path.suffix == ".json":
            text += path.read_text()
        else:
            text += pd.read_parquet(path, partitioning=None).to_csv(index=False)
    assert not [n for n in card_numbers if n in text]
    assert "Secret Street" not in text and "Secret Job" not in text
    assert not [year for year in range(1940, 2000) if f"{year}-06-15" in text]  # birth dates


def test_names_and_demographics_stay_in_their_own_tables(output):
    for path in write.output_files(output)[:-1]:
        columns = set(pd.read_parquet(path, partitioning=None).columns)
        table = path.relative_to(output).parts[0]
        assert ("name" in columns) == (table == "customers"), path
        assert bool(columns & {"gender", "age_range"}) == (table == "demographics"), path
    assert "name" not in read(output, "demographics/demographics.parquet")


def test_december_labels_are_hidden(output):
    t = all_transactions(output)
    december = t["transacted_at"] >= "2020-12-01"
    assert t.loc[december, "is_fraud"].isna().all()
    assert t.loc[~december, "is_fraud"].notna().all()
    queue = read(output, "demo_queue/queue.parquet")
    assert not {"is_fraud", "kind", "ring"} & set(queue.columns)
    assert "is_fraud" not in read(output, "features/demo/features.parquet")


def test_queue_has_the_right_mix_and_matches_its_answers(output):
    queue = read(output, "demo_queue/queue.parquet")
    answers = read(output, "answers/demo_queue/answers.parquet")
    assert answers["kind"].value_counts().to_dict() == SIZES
    assert (answers["is_fraud"] == (answers["kind"] == "fraud")).all()
    assert queue["transaction_id"].tolist() == answers["transaction_id"].tolist()
    assert queue["transacted_at"].is_monotonic_increasing
    assert set(FEATURES) <= set(queue.columns)


def test_features_line_up_with_ids(output):
    amounts = all_transactions(output).set_index("transaction_id")["amount"]
    for split in ("train", "validation", "test", "demo"):
        features = read(output, f"features/{split}/features.parquet")
        ids = read(output, f"feature_ids/{split}/ids.parquet")
        label = [] if split == "demo" else ["is_fraud"]
        assert list(features.columns) == label + list(FEATURES)
        assert features["amount"].tolist() == pytest.approx(
            amounts.loc[ids["transaction_id"]].tolist()
        )


def test_split_boundaries():
    times = ["2020-03-31 23:59:59", "2020-04-01", "2020-06-21 12:13:59", "2020-06-21 12:14:00"]
    times += ["2020-11-30 23:59:59", "2020-12-01"]
    got = assign_split(pd.Series(pd.to_datetime(times, format="ISO8601"))).tolist()
    assert got == ["train", "validation", "validation", "test", "test", "demo"]


def test_ips_and_devices_are_online_only(output):
    t = all_transactions(output)
    assert t["ip_address"].notna().equals(t["is_online"])
    assert t["device_id"].notna().equals(t["is_online"])
    network = ipaddress.ip_network("198.18.0.0/15")
    assert all(ipaddress.ip_address(ip) in network for ip in t["ip_address"].dropna().unique())


def test_ring_devices_link_december_to_known_fraud(output):
    rings = read(output, "answers/rings/rings.parquet")
    t = all_transactions(output).set_index("transaction_id")
    rings["month"] = t.loc[rings["transaction_id"], "transacted_at"].dt.month.to_numpy()
    december = rings[rings["month"] == 12]
    assert december["ring"].nunique() == 3
    for device in december["device_id"].unique():
        uses = t[t["device_id"] == device]
        assert uses["customer_id"].nunique() >= 2
        assert (uses["is_fraud"] == 1).any()


def test_ips_and_devices_do_not_depend_on_the_key(raw_dir, output, tmp_path, monkeypatch):
    """A KMS run and a local run make different tokens, but plant the same rings."""
    aws = FakeAws()
    monkeypatch.setattr(boto3, "client", aws.client)
    config = PrepConfig(
        raw_dir=raw_dir,
        out_dir=tmp_path / "out",
        tokenizer="kms",
        kms_key_id="alias/test",
        upload=True,
        bucket="test-bucket",
    )
    run(config, SIZES)

    local, kms = all_transactions(output), all_transactions(tmp_path / "out")
    assert not set(local["card_token"]) & set(kms["card_token"])
    same = ["transaction_id", "ip_address", "device_id"]
    pd.testing.assert_frame_equal(local[same], kms[same])

    assert aws.macs == 60
    assert aws.regions == {"kms": "us-west-2", "s3": "us-west-2"}
    assert {bucket for bucket, _ in aws.uploads} == {"test-bucket"}
    keys = [key for _, key in aws.uploads]
    assert keys[-1] == "prepared/manifest.json"
    assert "prepared/transactions/month=2020-12/data.parquet" in keys
    assert len(keys) == len(write.output_files(tmp_path / "out"))


class FakeAws:
    def __init__(self):
        self.macs, self.uploads, self.regions = 0, [], {}

    def client(self, service, region_name, **_):
        self.regions[service] = region_name
        return self

    def generate_mac(self, KeyId, MacAlgorithm, Message):
        self.macs += 1
        return {"Mac": hmac.new(b"kms", Message, hashlib.sha256).digest()}

    def upload_file(self, path, bucket, key):
        self.uploads.append((bucket, key))


def test_leak_check_catches_a_card_number(output, tmp_path, card_numbers):
    out = tmp_path / "copy"
    shutil.copytree(output, out)
    write.check_no_card_numbers(out, card_numbers)
    path = out / "customers" / "customers.parquet"
    good = pd.read_parquet(path)
    for bad in (f"card {card_numbers[0]}", int(card_numbers[0])):
        write.write_table(good.assign(note=bad), path)
        with pytest.raises(PrepError) as error:
            write.check_no_card_numbers(out, card_numbers)
        assert card_numbers[0] not in str(error.value)


def test_bad_raw_row_is_not_in_the_error(raw_dir, tmp_path, card_numbers):
    for name in ("fraudTrain.csv", "fraudTest.csv"):
        shutil.copy(raw_dir / name, tmp_path / name)
    with open(tmp_path / "fraudTest.csv", "a") as f:
        f.write(f"broken,{card_numbers[0]}\n")
    with pytest.raises(PrepError) as error:
        run(PrepConfig(raw_dir=tmp_path, out_dir=tmp_path / "out"), SIZES)
    assert card_numbers[0] not in str(error.value)
    assert error.value.__cause__ is None and error.value.__suppress_context__


def test_will_not_clear_a_folder_it_did_not_make(tmp_path):
    (tmp_path / "keep.txt").write_text("mine")
    with pytest.raises(PrepError):
        write.prepare_out_dir(tmp_path)
    assert (tmp_path / "keep.txt").exists()


def test_cli_runs_offline_by_default(raw_dir, tmp_path, monkeypatch, capsys):
    for name in ("FRAUDLENS_TOKENIZER", "FRAUDLENS_UPLOAD", "FRAUDLENS_RAW_DIR"):
        monkeypatch.delenv(name, raising=False)
    out = tmp_path / "out"
    assert main(["prep", "--raw-dir", str(raw_dir), "--out-dir", str(out)]) == 0
    assert "demo queue" in capsys.readouterr().out
    assert json.loads((out / "manifest.json").read_text())["tokenizer"] == "local"


def test_cli_reports_a_missing_file(tmp_path, capsys):
    assert main(["prep", "--raw-dir", str(tmp_path), "--out-dir", str(tmp_path / "out")]) == 1
    assert "Missing raw file" in capsys.readouterr().err
