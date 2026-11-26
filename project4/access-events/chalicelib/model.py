"""Your key design: how one event becomes DynamoDB item(s), and the keys each route queries.

The three access patterns (BRIEF.md) must each be answered by a Query or a GetItem,
never a Scan:
  P1  every access to building B on UTC day D, oldest first
  P2  the latest N accesses of user U, newest first
  P3  one event by its event_id

Write your design here first (it becomes "Data model" in your README):
  TODO A1: table(s), partition key and sort key values for P1, P2 and P3
"""
FIELDS = ["event_id", "building_code", "building_door_id", "user_identity", "access_time", "result"]

def building_day_pk(building_code, day):
    return "BLDG#" + building_code + "#" + day

def user_pk(user_identity):
    return "USER#" + user_identity

def event_pk(event_id):
    return "EVENT#" + event_id

def time_sk(access_time, event_id):
    return access_time + "#" + event_id

def items_for(event):
    """The item(s) to write for one valid, normalised event.
    Writing the same event again must produce exactly the same keys (idempotent)."""
    event_id = event["event_id"]
    access_time = event["access_time"]
    day = access_time[0:10]

    # copy the six fields so every item has the full event
    base = {}
    for field in FIELDS:
        if field in event:
            base[field] = event[field]

    # p1: building + day
    building_item = dict(base)
    building_item["pk"] = building_day_pk(event["building_code"], day)
    building_item["sk"] = time_sk(access_time, event_id)

    # p2: user
    user_item = dict(base)
    user_item["pk"] = user_pk(event["user_identity"])
    user_item["sk"] = time_sk(access_time, event_id)

    # p3: one event
    event_item = dict(base)
    event_item["pk"] = event_pk(event_id)
    event_item["sk"] = "EVENT"

    items = []
    items.append(building_item)
    items.append(user_item)
    items.append(event_item)
    return items


def public(item):
    """The event as the API returns it: the six FIELDS only, without your key attributes."""
    return {f: item[f] for f in FIELDS if f in item}
