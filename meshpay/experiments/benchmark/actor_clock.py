"""Keep network fault configuration separate from the actor phase clock."""


def actor_clock(attack, activation, start, length, duration):
    if attack != "none" or activation == "always":
        return attack
    if start < 0 or length <= 0 or start + length > duration:
        raise ValueError("timed authority window must fit inside injection")
    return "validator"


def phase_at(clock, elapsed, start, length):
    if clock == "none":
        return "always"
    if elapsed < start:
        return "pre_attack"
    return "during_attack" if elapsed < start + length else "post_attack"
