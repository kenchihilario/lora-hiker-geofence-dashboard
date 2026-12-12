"""Python model of the observed Hiker GPS-line design; does not execute the C++."""

import math
import re
import sys


# Approximate strtod's decimal/hex token syntax and leading C whitespace. The
# full-match check models requiring strtod's end pointer to reach the NUL byte.
_STRTOD_NUMBER = re.compile(
    r"[ \t\n\v\f\r]*[+-]?(?:"
    r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|"
    r"0[xX](?:[0-9a-fA-F]+(?:\.[0-9a-fA-F]*)?|\.[0-9a-fA-F]+)"
    r"(?:[pP][+-]?[0-9]+)?|"
    r"inf(?:inity)?|nan(?:\([a-zA-Z0-9_]*\))?"
    r")",
    re.IGNORECASE,
)


def is_finite_strtod_number(value: str) -> bool:
    """Model strtod(value, &end), full consumption, and isfinite(result)."""
    if not value or _STRTOD_NUMBER.fullmatch(value) is None:
        return False
    token = value.lstrip(" \t\n\v\f\r")
    try:
        parsed = float.fromhex(token) if re.match(r"[+-]?0x", token, re.IGNORECASE) else float(token)
    except ValueError:
        return False
    return math.isfinite(parsed)


def classify_phone_line(line: str) -> str:
    """Model processPhoneLine(): trim, handle PING, then validate GPS fields."""
    line = line.strip()
    if not line:
        return "IGNORE"
    if line == "PING":
        return "PING"
    if not (line.startswith("GPS,") and line.count(",") == 8
            and all(32 <= ord(char) <= 126 for char in line)):
        return "IGNORE"

    fields = line.split(",")
    node, lat, lon = fields[1], fields[2], fields[3]
    if not node or " " in node:
        return "IGNORE"
    if not is_finite_strtod_number(lat) or not is_finite_strtod_number(lon):
        return "IGNORE"
    return "GPS"


def main() -> int:
    passed = 0
    failed = 0

    def check(condition: bool, description: str) -> None:
        nonlocal passed, failed
        if condition:
            passed += 1
            print(f"PASS: {description}")
        else:
            failed += 1
            print(f"FAIL: {description}")

    check(classify_phone_line("GPS,N1,14.8,121.0,7.5,7,84,GOOD,00000") == "GPS",
          "well-formed GPS sample passes")
    check(classify_phone_line("  PING  ") == "PING", "trimmed PING is handled separately")
    check(classify_phone_line("  GPS,N1,14.8,121.0,7.5,7,84,GOOD,00000  ") == "GPS",
          "GPS line is trimmed before acceptance")
    check(classify_phone_line("GPS,N1,14.8,121.0,7.5,7,84,GOOD") == "IGNORE",
          "GPS line with the wrong comma count fails")
    check(classify_phone_line("XPS,N1,14.8,121.0,7.5,7,84,GOOD,00000") == "IGNORE",
          "line without GPS prefix fails")
    check(classify_phone_line("GPS,N1,14.8,121.0,7.5,7,84,GOOD,00000\u00e9") == "IGNORE",
          "non-ASCII GPS line fails printable check")

    # These formerly passed the syntax-only model; the node/coordinate cases
    # are now rejected by the Hiker validator.
    check(classify_phone_line("GPS,,14.8,121.0,7.5,7,84,GOOD,00000") == "IGNORE",
          "now rejected: empty node id")
    check(classify_phone_line("GPS,NODE WITH SPACE,14.8,121.0,7.5,7,84,GOOD,00000") == "IGNORE",
          "now rejected: node id contains a space")
    check(classify_phone_line("GPS,N1,not-a-lat,121.0,7.5,7,84,GOOD,00000") == "IGNORE",
          "now rejected: nonnumeric latitude")

    # strtod must consume the full field, and isfinite rejects NaN and infinity.
    check(classify_phone_line("GPS,N1,12abc,121.0,7.5,7,84,GOOD,00000") == "IGNORE",
          "now rejected: latitude has trailing text (12abc)")
    check(classify_phone_line("GPS,N1,,121.0,7.5,7,84,GOOD,00000") == "IGNORE",
          "now rejected: empty latitude")
    check(classify_phone_line("GPS,N1,14.8,1.2.3,7.5,7,84,GOOD,00000") == "IGNORE",
          "now rejected: longitude has multiple decimal points (1.2.3)")
    check(classify_phone_line("GPS,N1,14.8,-,7.5,7,84,GOOD,00000") == "IGNORE",
          "now rejected: bare minus longitude")
    check(classify_phone_line("GPS,N1,nan,121.0,7.5,7,84,GOOD,00000") == "IGNORE",
          "now rejected: non-finite latitude (nan)")
    check(classify_phone_line("GPS,N1,14.8,inf,7.5,7,84,GOOD,00000") == "IGNORE",
          "now rejected: non-finite longitude (inf)")

    # Still accepted: other fields remain unchecked, node text may be arbitrary
    # if nonempty and space-free, and coordinate range checks remain in bridge.
    check(classify_phone_line("GPS,N1,14.8,121.0,,7,84,,00000") == "GPS",
          "still accepted: empty non-node, non-coordinate fields")
    check(classify_phone_line("GPS,NODE!_?:,14.8,121.0,7.5,7,84,GOOD,00000") == "GPS",
          "still accepted: arbitrary printable non-space node text")
    check(classify_phone_line("GPS,N1,999.9,-999.9,7.5,7,84,GOOD,00000") == "GPS",
          "still accepted: out-of-range numeric coordinates")
    check(classify_phone_line("GPS,N1,0x10,121.0,7.5,7,84,GOOD,00000") == "GPS",
          "still accepted: 0x10 latitude (strtod accepts this hex number)")

    print(f"RESULT: {passed} PASS, {failed} FAIL")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
