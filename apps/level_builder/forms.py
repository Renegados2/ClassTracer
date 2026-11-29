"""Forms for the level builder: describe a level, then review the draft."""

from __future__ import annotations

import random

from django import forms

from apps.engine import blocks as B

from apps.levels.schema import MAX_NAME_LENGTH

from . import modes as builder_modes
from .ai import MAX_DESCRIPTION_LENGTH
from .ranges import MAX_LENGTH, TYPES, InputRange

RANGE_ROWS = 4  # CT_INPUT_1..4 on the page; the engine supports up to B.MAX_TAPES


def new_seed() -> int:
    return random.randrange(1, 2**31)


def mode_field() -> forms.ChoiceField:
    return forms.ChoiceField(
        required=False,  # missing = "default", the plain block level
        choices=builder_modes.choices(),
        initial="default",
        label="What students do",
        help_text="The exercise is built from the checked solution by ClassTracer, never by the AI.",
    )


class RangeFieldsMixin:
    """Adds one row of fields (type, min, max, length) per CT_INPUT_X."""

    def add_range_fields(self) -> None:
        for n in range(1, RANGE_ROWS + 1):
            self.fields[f"in{n}_type"] = forms.ChoiceField(
                required=False, choices=[("", "— not used —"), *TYPES.items()], label=f"CT_INPUT_{n}"
            )
            self.fields[f"in{n}_min"] = forms.IntegerField(required=False, label="min")
            self.fields[f"in{n}_max"] = forms.IntegerField(required=False, label="max")
            self.fields[f"in{n}_length"] = forms.IntegerField(required=False, min_value=0, max_value=MAX_LENGTH, label="length")

    def set_range_initial(self, ranges: list[InputRange]) -> None:
        for n, r in enumerate(ranges[:RANGE_ROWS], start=1):
            self.initial.update({f"in{n}_type": r.type, f"in{n}_min": r.min, f"in{n}_max": r.max, f"in{n}_length": r.length})

    def range_rows(self):
        return [
            {"tape": f"CT_INPUT_{n}", "fields": [self[f"in{n}_{part}"] for part in ("type", "min", "max", "length")]}
            for n in range(1, RANGE_ROWS + 1)
        ]

    def clean_ranges(self, data: dict) -> list[InputRange]:
        ranges: list[InputRange] = []
        gap = None
        for n in range(1, RANGE_ROWS + 1):
            kind = data.get(f"in{n}_type")
            if not kind:
                gap = gap or n
                continue
            if gap:
                self.add_error(f"in{n}_type", f"input tapes must be consecutive: set CT_INPUT_{gap} first")
                continue
            default = InputRange() if kind == "int" else InputRange(type=kind, min=1, max=5)
            values = {part: data.get(f"in{n}_{part}") for part in ("min", "max", "length")}
            found = InputRange(
                type=kind,
                min=default.min if values["min"] is None else values["min"],
                max=default.max if values["max"] is None else values["max"],
                length=default.length if values["length"] is None else values["length"],
            )
            for problem in found.problems():
                self.add_error(f"in{n}_type", f"CT_INPUT_{n}: {problem}")
            ranges.append(found)
        return ranges


class DescribeForm(RangeFieldsMixin, forms.Form):
    description = forms.CharField(
        max_length=MAX_DESCRIPTION_LENGTH,
        label="What should students' programs do?",
        help_text="Describe the task in your own words, e.g. “Read every number and write its double.”",
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["mode"] = mode_field()
        self.add_range_fields()
        if not self.is_bound:
            self.set_range_initial([InputRange()])

    def clean(self):
        data = super().clean()
        self.ranges = self.clean_ranges(data)
        return data


class ReviewForm(RangeFieldsMixin, forms.Form):
    name = forms.CharField(max_length=MAX_NAME_LENGTH)
    description = forms.CharField(required=False, max_length=MAX_DESCRIPTION_LENGTH, widget=forms.Textarea(attrs={"rows": 2}))
    solution_py = forms.CharField(
        label="Solution (Python)",
        help_text="Read with CT_INPUT_1.pop(0), write with CT_OUTPUT_1.append(x). It must convert to blocks.",
        widget=forms.Textarea(attrs={"rows": 10, "class": "mono code-input", "spellcheck": "false"}),
    )
    distractors = forms.MultipleChoiceField(
        required=False,
        choices=[(t, t) for t in B.BLOCKS],
        widget=forms.CheckboxSelectMultiple,
        label="Extra blocks (distractors)",
    )
    seed = forms.IntegerField(widget=forms.HiddenInput, min_value=1)
    confirmed = forms.BooleanField(required=False, label="These examples show what I meant")

    def __init__(self, *args, ranges: list[InputRange] | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["mode"] = mode_field()
        self.add_range_fields()
        if not self.is_bound:
            self.initial.setdefault("seed", new_seed())
            self.set_range_initial(ranges if ranges is not None else [InputRange()])

    def clean(self):
        data = super().clean()
        self.ranges = self.clean_ranges(data)
        return data
