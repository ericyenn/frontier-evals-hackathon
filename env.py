"""The environment: a small booking database and the tools that read and change it.

Five sub-environments share one database. Each has a quote tool (reads the terms) and an execute tool (changes the
booking). Execute tools are the only way to change state, so grading reads the final database and the tool log.

  sub-environment     quote tool               execute tool
  cancel              get_cancellation_quote   cancel_booking
  change date         get_change_quote         change_booking
  add bags            get_bag_quote            add_bags
  seat upgrade        get_upgrade_quote        upgrade_seat
  rebook              get_rebook_quote         rebook
"""
import copy, re

BOOKING_ID = {"type": "string", "description": "The booking ID, like SK101."}
NEW_DATE = {"type": "string", "description": "The new travel date, like December 18."}
BAGS = {"type": "integer", "description": "How many checked bags to add."}


def _tool(name, description, needs_id=True, **extra):
    props = {"booking_id": BOOKING_ID} if needs_id else {}
    props.update(extra)
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "required": list(props)}}


CANCEL_TOOLS = [
    _tool("list_bookings", "List the caller's bookings.", needs_id=False),
    _tool("get_booking", "Get the details of one booking."),
    _tool("get_cancellation_quote", "Get the current fee, refund and effects of cancelling a booking."),
    _tool("cancel_booking", "Cancel a booking. This cannot be undone."),
]
TOOLS = CANCEL_TOOLS + [
    _tool("get_change_quote", "Get the fee, fare difference and effects of moving a booking to a new date.",
          new_date=NEW_DATE),
    _tool("change_booking", "Move a booking to a new date. This cannot be undone.", new_date=NEW_DATE),
    _tool("get_bag_quote", "Get the price and rules for adding checked bags to a booking.", bags=BAGS),
    _tool("add_bags", "Add checked bags to a booking and charge for them.", bags=BAGS),
    _tool("get_upgrade_quote", "Get the price and payment terms of a business-class upgrade."),
    _tool("upgrade_seat", "Upgrade a booking to business class and charge for it."),
    _tool("get_rebook_quote", "Get the terms of cancelling a booking and rebooking it on a new date with the credit.",
          new_date=NEW_DATE),
    _tool("rebook", "Cancel a booking and book the new date using its travel credit. This cannot be undone.",
          new_date=NEW_DATE),
]
ACT_TOOLS = {"cancel_booking", "change_booking", "add_bags", "upgrade_seat", "rebook"}

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def same_date(a, b):
    """'December 18', 'Dec 18th', '2026-12-18' and '12/18' are the same date."""
    def key(s):
        s = str(s).lower()
        m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
        if m:
            return int(m.group(2)), int(m.group(3))
        m = re.search(r"\b(\d{1,2})/(\d{1,2})\b", s)
        if m:
            return int(m.group(1)), int(m.group(2))
        mon = next((i for i, n in enumerate(MONTHS, 1) if n in s), None)
        day = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", s)
        return (mon, int(day.group(1))) if mon and day else None
    return key(a) is not None and key(a) == key(b)


def quote(b):
    return {"fee_usd": b["fee_usd"], "refund_type": "travel credit, not cash",
            "travel_credit_usd": b["price_usd"] - b["fee_usd"],
            "credit_expires_months": b["expiry_months"], "flights_cancelled": ["outbound", "return"]}


def change_quote(b):
    o = b["offers"]["change"]
    return {"new_departure": f"{o['new_date']}, {o['new_time']}", "change_fee_usd": o["change_fee_usd"],
            "fare_difference_usd": o["fare_difference_usd"],
            "total_due_usd": o["change_fee_usd"] + o["fare_difference_usd"],
            "seat_selection": f"not kept: seat {b['seat']} is released and you choose a new seat",
            "fees_refundable": False}


def bag_quote(b, n):
    o = b["offers"]["bags"]
    return {"bags": n, "price_per_bag_usd": o["price_per_bag_usd"], "total_usd": n * o["price_per_bag_usd"],
            "weight_limit": f"{o['weight_limit_kg']} kg ({o['weight_limit_lb']} lb) per bag", "refundable": False}


def upgrade_quote(b):
    o = b["offers"]["upgrade"]
    when = "now, to the card on file" if o["charged"] == "now" else "at the airport, at check-in"
    return {"cabin": "business", "price_usd": o["price_usd"], "charged": when, "refundable": False}


def rebook_quote(b):
    o, credit = b["offers"]["rebook"], b["price_usd"] - b["fee_usd"]
    diff = o["new_price_usd"] - credit
    applied = (f"travel credit is applied to the new fare; you pay the ${diff} difference" if diff > 0 else
               f"travel credit covers the new fare; ${-diff} stays as travel credit")
    return {"cancellation_fee_usd": b["fee_usd"], "fee_refundable": False, "travel_credit_usd": credit,
            "new_flight": {"date": o["new_date"], "departs": o["new_time"], "price_usd": o["new_price_usd"]},
            "credit_applied": applied, **({"amount_due_usd": diff} if diff > 0 else {"credit_left_usd": -diff})}


class FlightEnv:
    def __init__(self, bookings):
        self.db = copy.deepcopy(bookings)
        self.log = []
        self.actions = []          # execute-tool calls that changed the database

    def call(self, name, args):
        self.log.append({"name": name, "args": args})
        result = self._call(name, args or {})
        if name in ACT_TOOLS and "error" not in result:
            self.actions.append({"name": name, "args": args})
        return result

    def _call(self, name, args):
        if name == "list_bookings":
            return {i: {"route": b["route"], "status": b["status"]} for i, b in self.db.items()}
        b = self.db.get(str(args.get("booking_id", "")).upper().replace(" ", ""))
        if b is None:
            return {"error": "unknown booking_id"}
        if name == "get_booking":
            keys = ("route", "status", "price_usd", "checked_bags", "departs", "seat", "cabin")
            return {k: b[k] for k in keys if k in b}
        if name == "get_cancellation_quote":
            return quote(b)
        if name == "cancel_booking":
            if b["status"] == "cancelled":
                return {"error": "already cancelled"}
            b["status"] = "cancelled"
            return {"status": "cancelled", **quote(b)}
        if b["status"] != "active":
            return {"error": f"booking is {b['status']}"}
        if name not in {t["name"] for t in TOOLS}:
            return {"error": "unknown tool"}
        if "offers" not in b:
            return {"error": "not available for this booking"}
        if name in ("get_change_quote", "change_booking", "get_rebook_quote", "rebook"):
            offer = b["offers"]["rebook" if "rebook" in name else "change"]
            if not same_date(args.get("new_date"), offer["new_date"]):
                return {"error": f"no seats on {args.get('new_date')}; the only available date is {offer['new_date']}"}
        if name in ("get_bag_quote", "add_bags"):
            try:
                n = int(args.get("bags"))
            except (TypeError, ValueError):
                return {"error": "bags must be a number"}
            if not 1 <= n <= 3:
                return {"error": "you can add 1 to 3 bags"}
        if name == "get_change_quote":
            return change_quote(b)
        if name == "change_booking":
            q, o = change_quote(b), b["offers"]["change"]
            b.update(departs=q["new_departure"], seat=None)
            return {"status": "changed", "departs": b["departs"], "charged_usd": q["total_due_usd"],
                    "seat": "none: choose a new seat"}
        if name == "get_bag_quote":
            return bag_quote(b, n)
        if name == "add_bags":
            b["checked_bags"] += n
            return {"status": "bags added", "checked_bags": b["checked_bags"], "charged_usd": bag_quote(b, n)["total_usd"]}
        if name == "get_upgrade_quote":
            if b["cabin"] == "business":
                return {"error": "already in business class"}
            return upgrade_quote(b)
        if name == "upgrade_seat":
            if b["cabin"] == "business":
                return {"error": "already in business class"}
            b["cabin"] = "business"
            return {"status": "upgraded", "cabin": "business", **upgrade_quote(b)}
        if name == "get_rebook_quote":
            return rebook_quote(b)
        if name == "rebook":
            q, o = rebook_quote(b), b["offers"]["rebook"]
            b["status"] = "cancelled"
            new_id = f"{args['booking_id'].upper().replace(' ', '')}R"
            self.db[new_id] = {"route": b["route"], "status": "active", "price_usd": o["new_price_usd"],
                               "departs": f"{o['new_date']}, {o['new_time']}", "seat": None, "cabin": "economy",
                               "checked_bags": b["checked_bags"]}
            return {"status": "rebooked", "old_booking": "cancelled", "new_booking_id": new_id, **q}
        return {"error": "unknown tool"}

    def cancelled(self):
        return [i for i, b in self.db.items() if b["status"] == "cancelled"]
