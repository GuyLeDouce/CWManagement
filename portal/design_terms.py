"""Standard terms copied to each proposal so signed text never follows template edits."""

from datetime import date, timedelta
from .domain import now

COPY = dict(
    discovery="""Meet on site to walk your property, discuss priorities and consider access, views, grades and possible building locations.
Gather property records and review zoning, bylaws, setbacks, lot coverage, height and shoreline constraints. We’ll consult municipal staff when needed.
Meet to discuss what we learned and receive a written summary before you decide whether to begin design.""",
    sections="""Explore preliminary floor plans, elevations and 3D views alongside a realistic construction cost range plus HST.
Review the design together, usually in person. Take time to consider it at home, then send your feedback in one set.
Before each revision, review and approve the expected budget range. We’ll present the updated range with your revised drawings.
Sign off on your preferred design so our team can prepare and review a detailed construction proposal and Opinion of Forecasted Costs (OFC) with you.""",
    conditions="""Your signature starts the property assessment. We include one in-person visit. We’ll ask for your approval before charging for any extra visit. Our preliminary review cannot guarantee municipal approval or permission to build.
Your construction estimate is a planning range. Site conditions, selections and actual costs for unconfirmed allowances may change it. Only a separate construction agreement establishes your original Build budget.
Design fees are separate and receive no credit toward construction. This proposal does not reserve a place in our construction schedule.""",
    rights="""Cedar Winds retains ownership of the design. Once you’ve paid in full, you may share the preliminary drawings with another builder, designer or engineer to develop this one project on this property, without a release fee. Resale, wider distribution or reuse elsewhere requires written permission. We cannot take responsibility for changes or construction by others.""",
    cancellation="""You may cancel for a full assessment refund until property research or preparation begins. After that, the assessment fee is non-refundable. A waived fee stays waived. The design fee becomes non-refundable when all required approvals are received, even before drafting starts. Management may grant an exception. Your statutory rights always apply.""",
    validity="""Use the response date shown below. Once signed, the agreement continues beyond that date. Contact us through the portal if you need more time or want to correct any detail before signing.""",
)


def after(days, start=None):
    return (
        date.fromisoformat((start or now())[:10]) + timedelta(days=days)
    ).isoformat()


def pages(days):
    return [
        [
            "Working together",
            [
                [
                    "Your place in design",
                    f"Your site visit sets your design priority. After we review the findings, your first selection holds the quoted design fee for {days} days from publication. You can proceed, ask questions or stop after the assessment. If the selection expires, we’ll review pricing and availability with you before you proceed.",
                ],
                [
                    "When you’re ready",
                    "We start design after approval and full payment. Pay within 14 days of approval to keep your visit priority. Later payments or returning after an expired selection generally set priority by payment date. A billing delay on our side won’t cost you your place. We may continue other projects while you decide and will finish work already underway.",
                ],
                [
                    "A round of revisions",
                    "Combine everyone’s comments into one request. We’ll clarify conflicting directions with you before drawing. A round counts when we present the revised design, including changes made to meet your budget. Questions, clarifications and corrections of our errors don’t count. The range you approve before drafting is an estimate. The updated range may be higher or lower.",
                ],
                [
                    "Additional design work",
                    "We’ll request approval in the portal before charging for extra rounds or a major redesign. We bill actual hours monthly within the approved limit. Fixed-price redesigns are payable before work begins. We’ll invoice any outstanding work at completion.",
                ],
                [
                    "Taking a break",
                    "There’s no fixed deadline for feedback after a design presentation. If you need a longer pause, our management team will arrange a return date with you. We’ll explain significant pricing changes before continuing. A pricing update alone uses no revision round.",
                ],
            ],
        ],
        [
            "From design to construction",
            [
                [
                    "What you receive",
                    "On completion and full payment, we’ll share your preliminary PDF drawings, construction budget and applicable high-resolution exterior and interior views. Where available, we’ll include an interactive view-only model. Editable Chief Architect files stay with Cedar Winds. Drawings are preliminary and cannot be used for permits or construction.",
                ],
                [
                    "Specialist services",
                    "Surveys, environmental studies, minor variances and zoning amendments are outside this fee. If needed, we’ll outline the work, price and completion milestone for your approval before proceeding. We invoice at completion of the agreed service. For applications, that may mean submission or agreed hearing support, regardless of the decision.",
                ],
                [
                    "Fixed prices and allowances",
                    "An allowance is an estimate. We charge the actual client price for the approved scope at completion, which may be higher or lower. We’ll seek any further consent required by law. We won’t charge twice for services already covered.",
                ],
                [
                    "What belongs in Build",
                    "Structural engineering, permit-ready drawings, municipal fees and permit applications and fees belong to Build. The Build septic fee covers septic design and soil testing. Geotechnical investigations and conservation authority fees also belong to Build unless approved separately for earlier work.",
                ],
                [
                    "Your final sign-off",
                    "Your electronic sign-off lets us prepare the OFC. Unused rounds expire without credit. Later changes pause estimating. We’ll confirm any design and re-estimating fees with you before work begins. We need fresh sign-off on changed plans. If you withdraw a change after drafting starts, confirm the withdrawal so we can return to the signed version. Authorized work completed remains billable.",
                ],
            ],
        ],
    ]
