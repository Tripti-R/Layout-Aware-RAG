"""Generate a small synthetic PDF that exercises the layout pipeline.

Page 1: running header/footer, title, two columns, heading at bottom of right column
Page 2: continues the section, ruled table with caption, vector bar chart with caption
Page 3: embedded image with caption, bullet list
Page 4: image-only (scanned) page, needs OCR
"""
from pathlib import Path

import pymupdf

LEFT = (50, 190, 290)
RIGHT = (320, 190, 560)

PARAS_LEFT = [
    "LEFTCOL Customer churn is the rate at which subscribers cancel their service. "
    "Telecom operators track churn monthly to plan retention campaigns.",
    "LEFTCOL Earlier studies relied on logistic regression and simple decision trees. "
    "These models were easy to explain but less accurate on imbalanced data.",
    "LEFTCOL Our dataset contains twenty thousand subscribers with usage and billing history.",
]
PARAS_RIGHT = [
    "RIGHTCOL We compare three classifiers: random forest, gradient boosting and logistic regression. "
    "Each model is tuned with five fold cross validation.",
    "RIGHTCOL Feature engineering covers tenure, monthly charges, support calls and contract type.",
    "RIGHTCOL The class imbalance is handled with weighted loss rather than oversampling.",
]


def _footer_header(page, number):
    page.insert_text((200, 30), "Journal of Test Documents", fontsize=8)
    page.insert_text((290, 775), f"Page {number}", fontsize=8)


def _para(page, x0, y, width, text, height=90):
    page.insert_textbox(pymupdf.Rect(x0, y, x0 + width - 20, y + height), text, fontsize=10)


def build(path: Path) -> Path:
    doc = pymupdf.open()

    # ---- page 1
    p = doc.new_page(width=612, height=792)
    _footer_header(p, 1)
    p.insert_text((50, 110), "Customer Churn Prediction Study", fontsize=18)
    p.insert_text((50, 170), "1. Introduction", fontsize=13)
    for i, text in enumerate(PARAS_LEFT):
        _para(p, LEFT[0], LEFT[1] + i * 110, 240, text)
    for i, text in enumerate(PARAS_RIGHT):
        _para(p, RIGHT[0], RIGHT[1] + i * 110, 240, text)
    p.insert_text((RIGHT[0], 650), "2. Results", fontsize=13)

    # ---- page 2
    p = doc.new_page(width=612, height=792)
    _footer_header(p, 2)
    _para(p, 50, 100, 510, "TABLEINTRO Table 1 reports accuracy precision and recall for each model on the held out test set. "
                           "Gradient boosting performed best across all three metrics.", 60)
    p.insert_text((50, 190), "Table 1. Model comparison results", fontsize=10)
    rows = [
        ["Model", "Accuracy", "Precision", "Recall"],
        ["Random Forest", "0.91", "0.89", "0.88"],
        ["Gradient Boosting", "0.93", "0.92", "0.90"],
        ["Logistic Regression", "0.84", "0.81", "0.80"],
    ]
    x0, y0, cw, rh = 50, 200, 120, 22
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            rect = pymupdf.Rect(x0 + c * cw, y0 + r * rh, x0 + (c + 1) * cw, y0 + (r + 1) * rh)
            p.draw_rect(rect, color=(0, 0, 0), width=0.8)
            p.insert_text((rect.x0 + 6, rect.y0 + 15), value, fontsize=10)
    _para(p, 50, 320, 510, "BARINTRO The following chart compares the accuracy of the three models.", 40)
    # vector bar chart
    p.draw_line((100, 520), (330, 520), width=1)
    p.draw_line((100, 380), (100, 520), width=1)
    for i, (h, color) in enumerate([(110, (0.2, 0.4, 0.8)), (125, (0.9, 0.5, 0.1)), (80, (0.3, 0.7, 0.4))]):
        p.draw_rect(pymupdf.Rect(120 + i * 70, 520 - h, 170 + i * 70, 520), color=None, fill=color)
    p.insert_text((100, 548), "Figure 1. Accuracy by model", fontsize=10)

    # ---- page 3
    p = doc.new_page(width=612, height=792)
    _footer_header(p, 3)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 140), False)
    pix.set_rect(pix.irect, (200, 100, 50))
    p.insert_image(pymupdf.Rect(100, 120, 300, 260), pixmap=pix)
    p.insert_text((100, 280), "Figure 2. Customer segments by tenure", fontsize=10)
    _para(p, 50, 320, 510, "SHAPTEXT Feature importance was explained with SHAP values. "
                           "Contract type and support calls were the strongest predictors of churn.", 60)
    p.insert_text((60, 420), "\u2022 Offer longer contracts to month to month customers", fontsize=10)
    p.insert_text((60, 436), "\u2022 Reduce support wait times for at risk accounts", fontsize=10)

    # ---- page 4: scanned (image only, no text layer)
    tmp = pymupdf.open()
    tp = tmp.new_page(width=612, height=792)
    tp.insert_text((60, 120), "SCANNED PAGE Conclusion and future work", fontsize=24)
    tp.insert_text((60, 170), "We plan to extend the study to streaming subscribers.", fontsize=18)
    scan = tp.get_pixmap(dpi=150, alpha=False)
    p = doc.new_page(width=612, height=792)
    p.insert_image(p.rect, pixmap=scan)

    doc.save(str(path))
    return path


if __name__ == "__main__":
    print(build(Path("sample.pdf")))
