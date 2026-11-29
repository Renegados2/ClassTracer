from django.core.exceptions import ValidationError
from django.db import models

from .modes import DEFAULT, MODE_NAMES, get_mode, is_registered
from .schema import SCHEMA_VERSION, LevelSchemaError, LevelSpec, validate_level

# First path segment of a schema issue -> model field it belongs to.
_ISSUE_FIELDS = {
    "name": "name",
    "description": "description",
    "inputs": "inputs",
    "expected_outputs": "expected_outputs",
    "blocks": "available_blocks",
    "solution": "solution",
}


class Level(models.Model):
    """One puzzle in an Activity. Its game data follows docs/level-schema.md."""

    activity = models.ForeignKey("activities.Activity", on_delete=models.CASCADE, related_name="levels")
    order = models.PositiveIntegerField(default=1, help_text="Position in the activity (ignored for the Test).")
    is_test = models.BooleanField(
        default=False, help_text="The activity's optional Test. Each activity has at most one."
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    inputs = models.JSONField(
        default=dict, blank=True, help_text='Input tapes, e.g. {"CT_INPUT_1": [1, 2, 3]}.'
    )
    expected_outputs = models.JSONField(
        default=dict, help_text='Expected output tapes, e.g. {"CT_OUTPUT_1": [2, 4, 6]}.'
    )
    available_blocks = models.JSONField(
        default=list, help_text='Allowed blocks, e.g. [{"type": "write", "label": "write"}].'
    )
    solution = models.JSONField(
        null=True, blank=True, help_text="Reference block program. When set, it must solve the level."
    )
    mode = models.CharField(
        max_length=32,
        choices=list(MODE_NAMES.items()),
        default=DEFAULT,
        help_text="What students do on this level (apps/levels/modes). default = build the program from blocks.",
    )
    mode_config = models.JSONField(
        default=dict, blank=True, help_text="Settings of the mode, validated by the mode's own schema. {} for default."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["activity", "is_test", "order", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["activity", "order"],
                condition=models.Q(is_test=False),
                name="unique_level_order_per_activity",
                violation_error_message="Another level in this activity already has this order.",
            ),
            models.UniqueConstraint(
                fields=["activity"],
                condition=models.Q(is_test=True),
                name="one_test_per_activity",
                violation_error_message="This activity already has a Test.",
            ),
        ]

    def __str__(self):
        return f"{self.name} (Test)" if self.is_test else self.name

    # --- schema bridge ------------------------------------------------------

    def to_schema_dict(self) -> dict:
        data = {
            "schema_version": SCHEMA_VERSION,
            "name": self.name,
            "description": self.description,
            "inputs": self.inputs,
            "expected_outputs": self.expected_outputs,
            "blocks": self.available_blocks,
        }
        if self.solution is not None:
            data["solution"] = self.solution
        return data

    def spec(self) -> LevelSpec:
        """Validated game data (raises LevelSchemaError)."""
        return validate_level(self.to_schema_dict(), check_solution=False)

    def apply_spec(self, spec: LevelSpec) -> None:
        data = spec.to_dict()
        self.name = data["name"]
        self.description = data["description"]
        self.inputs = data["inputs"]
        self.expected_outputs = data["expected_outputs"]
        self.available_blocks = data["blocks"]
        self.solution = data.get("solution")

    def get_mode(self):
        """The level's Mode (apps/levels/modes). Raises KeyError if it isn't implemented."""
        return get_mode(self.mode)

    def clean(self):
        errors: dict[str, list[str]] = {}
        spec = None
        try:
            spec = validate_level(self.to_schema_dict(), check_solution=True)
        except LevelSchemaError as exc:
            for issue in exc.issues:
                head = issue.path.split(".")[0].split("[")[0]
                field = _ISSUE_FIELDS.get(head, "__all__")
                errors.setdefault(field, []).append(str(issue))
        if not is_registered(self.mode):
            errors.setdefault("mode", []).append(f"The mode “{self.mode}” is not available yet.")
        elif spec is not None:
            for issue in self.get_mode().validate(self.mode_config, spec):
                errors.setdefault("mode_config", []).append(str(issue))
        if errors:
            raise ValidationError(errors)
