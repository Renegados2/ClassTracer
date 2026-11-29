"""Teacher pages for drafting a level with AI help.

Nothing is stored until the teacher presses "Approve & create level". The review
page is stateless: every request re-converts the solution and re-runs it in the
engine, so posted data can never smuggle in outputs.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.permissions import teacher_required
from apps.activities.models import Activity
from apps.engine import blocks as B

from . import ai, services
from .forms import DescribeForm, ReviewForm, new_seed


def _own_activity(request, pk) -> Activity:
    return get_object_or_404(Activity, pk=pk, owner=request.user)


def _render_review(request, activity, form, draft, notice=None, preview=None):
    derived = set(draft.derived_blocks) if draft else set()
    blocks = [{"type": t, "label": spec.label, "derived": t in derived} for t, spec in B.BLOCKS.items()]
    return render(
        request,
        "level_builder/review.html",
        {"activity": activity, "form": form, "draft": draft, "blocks": blocks, "notice": notice, "preview": preview},
    )


@login_required
@teacher_required
def describe(request, activity_pk):
    activity = _own_activity(request, activity_pk)
    form = DescribeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            result = services.propose(form.cleaned_data["description"], form.ranges, mode=form.cleaned_data["mode"] or "default")
        except (ai.AIUnavailable, ai.AIFailed) as exc:
            form.add_error(None, str(exc))
        else:
            if result.ok:
                proposal = result.proposal
                mode = form.cleaned_data["mode"] or "default"
                review = ReviewForm(
                    initial={"name": proposal.name, "description": proposal.description, "solution_py": proposal.solution_py, "mode": mode},
                    ranges=result.ranges,
                )
                draft = services.evaluate(proposal.solution_py, result.ranges, review.initial["seed"])
                preview = services.preview_mode(mode, proposal.name, proposal.description, draft, [])
                return _render_review(
                    request, activity, review, draft, notice="Draft from the AI. Check the examples before approving.", preview=preview
                )
            reason = result.rejected[0] if result.rejected else ""  # the first one is about the task itself
            form.add_error(
                None,
                "The AI's solution couldn't be turned into blocks (tried twice), so it was discarded"
                + (f". Reason: {reason}." if reason else ". ")
                + " The task may need something blocks can't do, such as looking at single letters of a text"
                " or using a list. Try describing the task differently, or write the solution yourself.",
            )
    return render(request, "level_builder/describe.html", {"activity": activity, "form": form})


@login_required
@teacher_required
def review(request, activity_pk):
    activity = _own_activity(request, activity_pk)
    if request.method != "POST":
        return _render_review(request, activity, ReviewForm(), None)

    data = request.POST.copy()
    action = data.get("action", "check")
    if action == "reroll":
        data["seed"] = str(new_seed())
    form = ReviewForm(data)
    if not form.is_valid():
        return _render_review(request, activity, form, None)

    draft = services.evaluate(form.cleaned_data["solution_py"], form.ranges, form.cleaned_data["seed"])
    if draft.conversion_error:
        form.add_error("solution_py", draft.conversion_error)
    data = form.cleaned_data
    data["mode"] = data.get("mode") or "default"
    preview = services.preview_mode(data["mode"], data["name"], data["description"], draft, data["distractors"])
    if action != "approve":
        return _render_review(request, activity, form, draft, preview=preview)

    if not form.cleaned_data["confirmed"]:
        form.add_error("confirmed", "Confirm that the examples show what you meant.")
    elif not draft.ok or not preview.ok:
        form.add_error(None, "Fix the problems above before approving.")
    else:
        try:
            level = services.create_level(
                activity, data["name"], data["description"], draft, data["distractors"], mode=data["mode"]
            )
        except services.LevelSchemaError as exc:
            for issue in exc.issues:
                form.add_error(None, str(issue))
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"Level “{level.name}” created. You can fine-tune labels and restrictions here.")
            return redirect("teach:level_edit", pk=level.pk)
    return _render_review(request, activity, form, draft, preview=preview)
