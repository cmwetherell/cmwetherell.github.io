"""
Checks the Dutch engine against the official World Rapid 2026 pairings: every
round in the snapshot must be reproduced exactly (opponents, colours and bye),
by the Python solver and the C++ one alike.

    python chessSim/testSwissDutch.py
"""

import json

from simWorldRapid import DATA, load_state
from swissDutch import pair_round
from swissDutchNative import solver


def main():
    with open(DATA) as f:
        data = json.load(f)
    failed = False
    for k, rnd in enumerate(data["rounds"]):
        by_id = load_state(data, k)[0]
        official = {(w, b) for w, b, _ in rnd["games"]}
        present = {i for pair in official for i in pair} | ({rnd["bye"]} - {None})
        boards, bye = pair_round([by_id[i] for i in present],
                                 last_round=k == data["total_rounds"] - 1, rounds_played=k)
        # the C++ solver must agree with the Python one
        failed |= (boards, bye) != pair_round([by_id[i] for i in present], rounds_played=k,
                                              last_round=k == data["total_rounds"] - 1,
                                              solver=solver)
        good = len(official & set(boards))
        failed |= good != len(official) or bye != rnd["bye"]
        print(f"round {k + 1:>2}: {good}/{len(official)} boards identical, "
              f"bye {'ok' if bye == rnd['bye'] else f'{bye} != {rnd['bye']}'}")
    raise SystemExit(failed)


if __name__ == "__main__":
    main()
