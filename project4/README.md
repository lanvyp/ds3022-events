# Building Access Events Pipeline

**Author:** Lanvy Phan
**DS 3022 Data Project 4, Fall 2026**

## How to run

4 terminals. Every terminal starts in `ds3022-events`.

```bash
# setup (once)
git clone https://github.com/lanvyp/ds3022-events.git
cd ds3022-events
python3 -m venv .venv
source .venv/bin/activate
pip install "moto[server]" boto3 chalice pytest
```

```bash
# terminal 1: emulator (leave running)
source .venv/bin/activate
moto_server -p 9324
```

```bash
# terminal 2: work, create the stack FIRST
source .venv/bin/activate
cd project4
python kit/stack.py create
```

```bash
# terminal 3: lambda, start AFTER the stack (leave running)
source .venv/bin/activate
cd project4
python kit/local_lambda.py
```

```bash
# terminal 4: api (leave running)
source .venv/bin/activate
cd project4/access-events
chalice local --stage local --port 8000
```

```bash
# terminal 2 again: upload files, check, tests
python kit/doors.py normal
python kit/check_project.py
cd access-events
pytest -q
```

- The emulator forgets everything when it stops. After a restart, run `stack.py create` again, then restart terminal 3.

## Architecture

```
reader file -> S3 bucket -> trigger (*.json) -> on_file
  -> validate (R1-R6, UTC) -> 3 items per event -> table "access"
  -> one row per file -> table "file_log"
  -> API routes read the tables

error path: on_file raises -> retry x3 -> DLQ -> fix -> redrive.py --go
```

- **Bucket:** `ds3022-access-events`
- **Function:** `on_file` in `app.py`
- **Tables:** `access` (events) and `file_log` (one row per file)
- **DLQ:** `access-file-dlq`

## Data model

One table, `access`, with generic keys `PK` (partition key) and `SK` (sort key), both strings. Each event is written as **three items**, one per access pattern. Every item also holds the six event fields.

| Pattern | Table | Partition key | Sort key | Operation |
|---|---|---|---|---|
| P1 building + day | access | `BLDG#A01#2026-12-01` | `2026-12-01T08:15:23Z#A01-23-20261201081523-7f3a` | Query, oldest first |
| P2 user, newest first | access | `USER#mst3k` | `2026-12-01T08:15:23Z#A01-23-20261201081523-7f3a` | Query, newest first (`ScanIndexForward=False`), `Limit=N` |
| P3 one event | access | `EVENT#A01-23-20261201081523-7f3a` | `EVENT` | GetItem |

Example item (the P2 item for the event above):

```json
{
  "PK": "USER#mst3k",
  "SK": "2026-12-01T08:15:23Z#A01-23-20261201081523-7f3a",
  "event_id": "A01-23-20261201081523-7f3a",
  "building_code": "A01",
  "building_door_id": "23",
  "user_identity": "mst3k",
  "access_time": "2026-12-01T08:15:23Z",
  "result": "granted"
}
```

`access_time` is stored in ISO format in UTC, so sorting the text also sorts by time. The day in the P1 key is the UTC day. Adding `event_id` at the end of the sort key keeps it unique when two swipes happen in the same second.

## Design decisions

1. **Keys.**
   - Each question has its own partition key (`BLDG#`, `USER#`, `EVENT#`), so every answer is one Query or GetItem, never a Scan.
   - Cost: 3 writes per event (46 events → 138 items in my first run).
   - Worth it, because the security office needs fast reads.
   - The old key had no building or user, and 2 swipes in the same second overwrote each other.

2. **Hot partitions.**
   - At 08:30 on a Monday, the busiest building's partition for that day gets the most writes (for example `BLDG#A01#2026-11-30`).
   - With 100x more readers, I'd split it into 10 shards (`#0` to `#9`) and have P1 query all 10.

3. **Idempotency.**
   - Same `event_id` = same event = same keys.
   - **Re-uploaded file:** items overwritten, count unchanged (C1: 15 → 15), and the same `/files` row is overwritten.
   - **Reader retry (new file name):** same items overwritten, but one new `/files` row.
   - **Same event twice in one file:** the duplicate is removed before the batch write, so it's stored once.

4. **Data errors vs infrastructure errors.**
   - **Data errors** (bad JSON, rows that break R1–R6): logged, and the function returns. No retry, because it would fail the same way. Example: C3, broken file `rejected` on attempt 1 only.
   - **Infrastructure errors** (missing table, S3 down): raise, so Lambda retries. These can work after a fix. Example: C4, wrong table name → 3 tries → DLQ → redrive → `ok`.

5. **Time.**
   - UTC keeps every reader on the same clock.
   - `00:30+01:00` becomes `23:30Z` the day before, so it goes under that day.
   - Late events (C6) land on the right day because the key uses `access_time`, not arrival time.

6. **Cost and limits.**
   - 1M events/day ÷ 50 per file = 20,000 files/day ≈ **600,000 Lambda runs/month**.
   - Lambda: $0.20 per 1M requests + $0.0000166667 per GB-s. The free tier is 1M requests + 400,000 GB-s, so this is about **$0**.
   - DynamoDB: 3 writes per event ≈ **90M writes/month** × $0.625 per million ≈ **$56/month**.
   - Most of the cost is DynamoDB writes, because of the 3-items design.
   - I'd stop using Lambda for a constant, huge stream (Kafka, like Project 3) or for files that take more than 15 minutes.
   - Sources: [Lambda pricing](https://aws.amazon.com/lambda/pricing/), [DynamoDB on-demand pricing](https://aws.amazon.com/dynamodb/pricing/on-demand/)

## Chaos round

| Card | Prediction | What I did | Numbers before → after | Explanation |
|---|---|---|---|---|
| C1 Same file twice | Building count unchanged, still one `/files` row for the file, 2 REPORTs in the Lambda terminal | `doors.py normal --files 1`, then `doors.py again uploads/D04-18/20261130T131954-acb2.json` | D04 on 2026-11-30: 15 → 15; `/files` rows 11 → 11; my file's `processed_at` 13:19:54 → 13:21:45; Lambda terminal: 2 REPORTs (9 valid each) | The Lambda ran twice, but `model.items_for` builds the keys only from the event itself (`PK` = `BLDG#D04#2026-11-30`, `SK` = `access_time#event_id`), so the second run wrote the same 27 items and `put_item` overwrote them. `file_log` is keyed by `file_key` (the file name), so its row was replaced and only `processed_at` changed. |
| C4 Broken config, DLQ, redrive | `ResourceNotFoundException`, 3 attempts about 10 s apart, GAVE UP and sent to the DLQ for both files; after the fix and redrive, both `ok` | Changed `ACCESS_TABLE` to `"acess"` in `.chalice/config.json` (stage local), restarted `local_lambda.py`, `doors.py normal --files 2`, `redrive.py`, fixed the name, restarted, `redrive.py --go` | DLQ: 0 → 2 → 0; attempts 1/2/3 at 14:28:41, 14:28:52, 14:29:02; after redrive: F06 11 valid, J10 7 valid, both `ok` on attempt 1 | A missing table is an infrastructure error, not bad data, so `on_file` lets the DynamoDB error raise: Lambda retries, and once it's fixed the same file succeeds. Bad JSON (C3) is caught and logged as `rejected`, because retrying it would give the same result every time. Without a DLQ, the 2 files would have been lost after the 3rd attempt and their 18 events would never have reached the table. |
| C3 Bad rows and a file that is not JSON | `bad`: `partial`, 10 valid, 6 rejected, one reason per rule. `broken`: `rejected`, attempt 1 only, no retries | `doors.py bad`, then `doors.py broken` | `/files` rows 7 → 9; `bad` (J10-47): `partial`, 10 valid, 6 rejected (R1 missing user_identity, R2 unknown building, R3 door not 10-69, R4 bad user_identity, R5 access_time in the future, R6 result not granted/denied); `broken` (C03-33): `rejected`, "not JSON: Unterminated string", attempt 1 only (7 ms) | These are data errors, not infrastructure errors. `validate.split` checks each event and keeps the 10 good ones, so one bad row doesn't block the whole file. The broken file is caught by the `try/except` around `json.loads`, logged as `rejected`, and the function returns normally. Retrying it would be useless because the file itself is cut in half: it would fail the same way every time, and the retries would only fill up the DLQ. |

![Lambda terminal during card C4](docs/c4_lambda.png)

## API

All calls go to `http://127.0.0.1:8000`. These are real responses from my API, shortened with `...`.

- **P1: building + day**, oldest first

  ```
  GET /buildings/J10/access?date=2026-11-30
  {"building_code": "J10", "date": "2026-11-30", "count": 30, "events": [
    {"event_id": "J10-36-20261130122605-1371", "building_code": "J10", "building_door_id": "36",
     "user_identity": "ixs1jjl", "access_time": "2026-11-30T12:26:05Z", "result": "denied"}, ...]}
  ```

- **After hours**: granted entries between 22:00 and 06:00 UTC

  ```
  GET /buildings/J10/after-hours?date=2026-11-30
  {"building_code": "J10", "date": "2026-11-30", "count": 0, "events": []}
  ```

  - 0 here, because my test files were uploaded in the afternoon (the check's own files found 2).

- **P2: user's latest N**, newest first

  ```
  GET /users/ixs1jjl/access?limit=2
  {"user_identity": "ixs1jjl", "count": 2, "events": [
    {"event_id": "G07-58-20261130124429-dd6f", ..., "access_time": "2026-11-30T12:44:29Z", "result": "granted"},
    {"event_id": "J10-36-20261130122605-1371", ..., "access_time": "2026-11-30T12:26:05Z", "result": "denied"}]}
  ```

- **P3: one event**

  ```
  GET /events/J10-36-20261130122605-1371
  {"event_id": "J10-36-20261130122605-1371", "building_code": "J10", "building_door_id": "36",
   "user_identity": "ixs1jjl", "access_time": "2026-11-30T12:26:05Z", "result": "denied"}
  ```

  - Unknown id → `404 {"Code": "NotFoundError", "Message": "event NOPE not found"}`

- **Files**: the processing log, newest first

  ```
  GET /files
  [{"file_key": "uploads/C03-33/20261130T135003-4515.json", "status": "rejected", "valid": 0, "rejected": 1,
    "reasons": ["not JSON: Unterminated string ..."]}, ...]
  ```

## Tests

- **Run:** `cd project4/access-events`, then `pytest -q`
- **Result:** 14 tests, all pass (`14 passed in 1.23s`)
- **What they cover:**
  - Rules R1–R6: each bad event is rejected with the right rule number
  - Keys: 3 items per event, same event → same keys
  - UTC: times are converted to UTC (00:30+01:00 → 23:30Z the day before)
  - Routes: P1, after-hours, P2, P3, plus 400 (no date) and 404 (unknown id)
- **Broken on purpose:**
  - Put `#` in front of the 2 R3 lines in `chalicelib/validate.py` (the `building_door_id` 10–69 check)
  - Result: `1 failed, 13 passed`, with `FAILED tests/test_app.py::test_rules[change2-R3] - AttributeError: 'NoneType' object has no attribute 'startswith'`
  - Why: the bad door was accepted, so there was no R3 reason (`None`)
  - Removed the `#` → 14 passed again

![check_project.py output](docs/check.png)

## Reflection

Before this, I thought a pipeline always had something running, like my Kafka consumer in Project 3. Here, nothing runs until a file lands in S3. Then the function runs once and stops. I learned that errors need a plan. Bad data should fail once and be logged. A broken setting should retry and go to the DLQ, so nothing is lost. I also learned to design DynamoDB keys from the questions first. 3 items per event felt like a lot, but every read is now one fast Query. I'd use this style for bursty file uploads, Kafka (Project 3) for a constant stream, and dbt batch (Project 2) for analytics that don't need answers in seconds.

## Acknowledgements

- **Instructor:** the kit, worksheets, and code pack (same key design as mine, with `PK`/`SK` in capitals)
- **Reused code:** the `on_file` structure from `s3_lambda/sensor-files/app.py`
- **AI:** used Claude to help design the keys, fix terminal errors, and draft this README. I checked it all by running `check_project.py` (all live checks OK), `pytest` (14 passed), and my own chaos numbers.