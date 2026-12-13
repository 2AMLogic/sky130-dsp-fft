"""Candidate definitions for the 256-point growth-schedule study in decision 0006."""

# The study: what varies is `stage_widths` and `twiddle_width`; every other key
# comes from the base parameter file. `note` records why each row is here.
# AC 3: the current placeholder is present, and rows 2-6 all grow by less than
# one bit per stage.
CANDIDATES = (
    {
        "name": "placeholder (1 bit/stage)",
        "stage_widths": (17, 18, 19, 20, 21, 22, 23, 24),
        "twiddle_width": 16,
        "note": "the committed placeholder; the baseline every figure on main rests on",
    },
    {
        "name": "0002 reference point",
        "stage_widths": (17, 18, 18, 19, 19, 20, 20, 21),
        "twiddle_width": 16,
        "note": "+1 bit at the first stage then 1 per two stages, 21-bit core output; "
        "spec/decisions/0002 carries this as a reference point from the "
        "superseded dblclockfft candidate, not as a property of the chosen generator",
    },
    {
        "name": "0002 reference point, tw=14",
        "stage_widths": (17, 18, 18, 19, 19, 20, 20, 21),
        "twiddle_width": 14,
        "note": "same schedule with a cheaper twiddle, to separate the two axes",
    },
    {
        "name": "half bit/stage",
        "stage_widths": (17, 17, 18, 18, 19, 19, 20, 20),
        "twiddle_width": 16,
        "note": "growth every second stage from input_width+1",
    },
    {
        "name": "flat at input+1",
        "stage_widths": (17, 17, 17, 17, 17, 17, 17, 17),
        "twiddle_width": 16,
        "note": "one guard bit, no growth",
    },
    {
        "name": "zero growth",
        "stage_widths": (16, 16, 16, 16, 16, 16, 16, 16),
        "twiddle_width": 16,
        "note": "the narrowest generator-legal schedule for a 16-bit input",
    },
    {
        "name": "front-loaded growth",
        "stage_widths": (18, 20, 21, 22, 22, 22, 22, 22),
        "twiddle_width": 16,
        "note": "widest total; included because it shows minimum SQNR is not "
        "monotone in the width sum",
    },
    {
        "name": "placeholder, tw=12",
        "stage_widths": (17, 18, 19, 20, 21, 22, 23, 24),
        "twiddle_width": 12,
        "note": "twiddle axis below the knee, placeholder schedule held fixed",
    },
    {
        "name": "placeholder, tw=20",
        "stage_widths": (17, 18, 19, 20, 21, 22, 23, 24),
        "twiddle_width": 20,
        "note": "twiddle axis above the knee, placeholder schedule held fixed",
    },
)
