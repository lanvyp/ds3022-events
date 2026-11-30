# TODO: your project title

**Author:** TODO
**DS 3022 Data Project 4, Fall 2026**

> There is no interview for this project: this README is where you explain and defend your pipeline. Fill in the title, your name and every italic placeholder, then delete this note. Keep the headings: `kit/check_project.py` looks for them.

## How to run

_(replace: the exact commands, in order, from a fresh clone of your repository. A classmate will follow them on Thu 03 Dec without asking you. Include the virtual environment, the four terminals (emulator, `kit/stack.py create`, `kit/local_lambda.py`, `chalice local`), uploading files with `kit/doors.py`, the check and the tests:)_

```bash
cd project4
python kit/check_project.py
```

## Architecture

_(replace: a diagram (an image in docs/ or a text diagram) of reader files → bucket → trigger → `on_file` → your table(s) → routes, plus the error path (retries, dead-letter queue, redrive). Use your own names.)_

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

Answer each in 2-4 sentences, in your own words, with your own numbers.

1. **Keys.** _(replace: why these keys answer P1, P2 and P3 without a Scan. What does a write cost (how many items per event), and why is that worth it? Why was the starting key (event_key + access_time) not enough?)_
2. **Hot partitions.** _(replace: which partition gets the most writes at 08:30 on a Monday? What would you change if the university had 100 times more readers?)_
3. **Idempotency.** _(replace: what makes two events "the same"? What happens, item by item, on a re-uploaded file, a reader retry and an event repeated inside one file?)_
4. **Data errors vs infrastructure errors.** _(replace: which problems you record and return, which you let raise, and why. Give one example of each from your chaos round.)_
5. **Time.** _(replace: why you store UTC, what happens to an event at 00:30+01:00, and how late events (card C6) end up on the right day.)_
6. **Cost and limits.** _(replace: at 1 million events a day in files of 50 events, about how many Lambda invocations a month, and what they cost (use the AWS pricing page; cite it). How many DynamoDB writes does your design make, and what do they cost on demand? When would you stop using Lambda for this?)_

## Chaos round

| Card | Prediction | What I did | Numbers before → after | Explanation |
|---|---|---|---|---|
| C1 Same file twice | Building count unchanged, still one `/files` row for the file, 2 REPORTs in the Lambda terminal | `doors.py normal --files 1`, then `doors.py again uploads/D04-18/20261130T131954-acb2.json` | D04 on 2026-11-30: 15 → 15; `/files` rows 11 → 11; my file's `processed_at` 13:19:54 → 13:21:45; Lambda terminal: 2 REPORTs (9 valid each) | The Lambda ran twice, but `model.items_for` builds the keys only from the event itself (`PK` = `BLDG#D04#2026-11-30`, `SK` = `access_time#event_id`), so the second run wrote the same 27 items and `put_item` overwrote them. `file_log` is keyed by `file_key` (the file name), so its row was replaced and only `processed_at` changed. |
| C4 Broken config, DLQ, redrive | `ResourceNotFoundException`, 3 attempts about 10 s apart, GAVE UP and sent to the DLQ for both files; after the fix and redrive, both `ok` | Changed `ACCESS_TABLE` to `"acess"` in `.chalice/config.json` (stage local), restarted `local_lambda.py`, `doors.py normal --files 2`, `redrive.py`, fixed the name, restarted, `redrive.py --go` | DLQ: 0 → 2 → 0; attempts 1/2/3 at 14:28:41, 14:28:52, 14:29:02; after redrive: F06 11 valid, J10 7 valid, both `ok` on attempt 1 | A missing table is an infrastructure error, not bad data, so `on_file` lets the DynamoDB error raise: Lambda retries, and once it's fixed the same file succeeds. Bad JSON (C3) is caught and logged as `rejected`, because retrying it would give the same result every time. Without a DLQ, the 2 files would have been lost after the 3rd attempt and their 18 events would never have reached the table. |
| C3 Bad rows and a file that is not JSON | `bad`: `partial`, 10 valid, 6 rejected, one reason per rule. `broken`: `rejected`, attempt 1 only, no retries | `doors.py bad`, then `doors.py broken` | `/files` rows 7 → 9; `bad` (J10-47): `partial`, 10 valid, 6 rejected (R1 missing user_identity, R2 unknown building, R3 door not 10-69, R4 bad user_identity, R5 access_time in the future, R6 result not granted/denied); `broken` (C03-33): `rejected`, "not JSON: Unterminated string", attempt 1 only (7 ms) | These are data errors, not infrastructure errors. `validate.split` checks each event and keeps the 10 good ones, so one bad row doesn't block the whole file. The broken file is caught by the `try/except` around `json.loads`, logged as `rejected`, and the function returns normally. Retrying it would be useless because the file itself is cut in half: it would fail the same way every time, and the retries would only fill up the DLQ. |

![Lambda terminal during card C4](docs/c4_lambda.png)

## API

_(replace: one example call and a shortened response for each of the five routes, taken from your own running API.)_

## Tests

_(replace: how to run them, how many there are, what they cover (one line per test or group), and one test you made fail on purpose to prove it can fail.)_

![check_project.py output](docs/TODO.png)

## Reflection

_(replace: about 150 words, first person. What did you learn about event-driven and serverless systems that you did not know before Thu 19 Nov? Compare this pipeline with Project 2 or Project 3: when would you choose each style?)_

## Acknowledgements

_(replace: everyone who helped you and how (classmates, instructor, online sources), code you reused (for example from s3_lambda/ in this repository), and any AI assistance: what for, and how you checked the result. Write "None" if there is nothing to declare.)_
