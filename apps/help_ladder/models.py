from django.db import models


class LevelHint(models.Model):
    """A hint the teacher wrote for one level. It comes first on the hint ladder, before AI."""

    level = models.OneToOneField("levels.Level", on_delete=models.CASCADE, related_name="ladder_hint")
    text = models.TextField(max_length=600, help_text="Point at the problem, don't give the answer. Shown after a few failed tries.")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"hint for {self.level}"
