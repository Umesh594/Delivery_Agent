"""The exactly-four outcome tools the model may call. There is no refund or
discount tool anywhere in this schema — a structural guarantee (M6), not a
prompting convention. The model cannot free-text an outcome into existence;
resolving a conversation requires calling one of these.
"""

TOOLS = [
    {
        "name": "reschedule",
        "description": "Capture a new delivery re-attempt date and time the customer agreed to.",
        "input_schema": {
            "type": "object",
            "properties": {
                "date": {
                    "type": "string",
                    "description": "The actual re-attempt date in YYYY-MM-DD format, computed by you from "
                                   "today's date (given in the system prompt) and what the customer said "
                                   "(e.g. 'this Saturday', 'next Monday', 'tomorrow', or an explicit date). "
                                   "Never a date before today.",
                },
                "slot": {
                    "type": "string",
                    "enum": ["morning", "afternoon", "evening"],
                    "description": "Time-of-day window the customer agreed to.",
                },
                "time_window": {
                    "type": "string",
                    "description": "The customer's own specific time window, verbatim, if they gave one "
                                   "(e.g. '2-5 pm', '4-8 pm'). Empty string if they only gave a general "
                                   "part of day (morning/afternoon/evening).",
                },
            },
            "required": ["date", "slot"],
        },
    },
    {
        "name": "correct_address",
        "description": "Capture a corrected delivery address with pincode, after the customer confirms it.",
        "input_schema": {
            "type": "object",
            "properties": {
                "line1": {"type": "string", "description": "Street address line, without the landmark."},
                "landmark": {"type": "string", "description": "A nearby landmark, if given. Empty string if none."},
                "city": {"type": "string", "description": "City, if mentioned. Empty string if not."},
                "pincode": {"type": "string", "description": "6-digit Indian pincode."},
            },
            "required": ["line1", "pincode"],
        },
    },
    {
        "name": "landmark",
        "description": "Append a landmark/delivery-instruction note to the existing address, without replacing it (e.g. 'near the blue gate').",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "The landmark or delivery instruction text."},
            },
            "required": ["text"],
        },
    },
    {
        "name": "switch_prepaid",
        "description": "Switch the shipment's payment mode from COD to prepaid, when the customer says they can't pay cash on delivery but still want the order.",
        "input_schema": {"type": "object", "properties": {}},
    },
]
