# 0067: Help texts have a short part and a "More" part

**Status:** accepted

**Context:** Some settings need 30 to 75 words of explanation: limits, costs, and what is sent to whom. With all of it in view, the form was hard to read, and people who skip long texts also missed the important sentence.

**Decision:** Below a field stands at most what is needed to decide: what it does, what it costs, and anything that is missing first. The rest follows in a small part that opens with "More" (`templates/more.html`). A warning about who can see something is never folded away.

**Why:**

- The short part fits in one or two lines, so fields stay close to each other.
- `<details>` works without JavaScript and with a keyboard. Screen readers hear which field each "More" belongs to.
- The field stays connected to the short part, so a screen reader does not read 75 words for each checkbox.

**Rejected alternatives:**

- **A question mark that shows the text on hover:** does not work with fingers, and hides that there is more to know.
- **Moving the explanations to the guide:** people would leave the form to understand it.
- **Deleting the details:** limits and costs would be known only after they are met.

**Consequences:**

- Whoever adds a setting has to decide which sentence is needed for the decision.
- Details need one more click.
