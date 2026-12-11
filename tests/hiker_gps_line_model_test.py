"""Python model of observed Hiker GPS-line acceptance; does not execute the C++."""

import sys


def classify_phone_line(line: str) -> str:
    """Model processPhoneLine(): trim, handle PING, then check GPS syntax only."""
    line = line.strip()
    if not line:
        return "IGNORE"
    if line == "PING":
        return "PING"
    if (line.startswith("GPS,") and line.count(",") == 8
            and all(32 <= ord(char) <= 126 for char in line)):
        return "GPS"
    return "IGNORE"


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

    malformed_empty = "GPS,,14.8,121.0,,7,84,,00000"
    malformed_numeric = "GPS,N1,not-a-lat,121.0,7.5,7,84,GOOD,00000"
    arbitrary_node = "GPS,NODE WITH SPACES,14.8,121.0,7.5,7,84,GOOD,00000"
    check(classify_phone_line(malformed_empty) == "GPS",
          "empty node and other empty fields still pass today")
    check(classify_phone_line(malformed_numeric) == "GPS",
          "nonnumeric latitude still passes today")
    check(classify_phone_line(arbitrary_node) == "GPS",
          "arbitrary printable node ID still passes today")

    print(f"RESULT: {passed} PASS, {failed} FAIL")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
