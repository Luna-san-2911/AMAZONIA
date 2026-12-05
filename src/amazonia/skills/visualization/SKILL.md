---
name: visualization
description: Create and critique reproducible scientific figures, graphs and illustrations using accessible palettes, user R themes and Nature-inspired publication specifications; prefer editable PDF.
---

## Workflow

- Follow the PaperVizAgent-inspired reference, plan, style, render and critique loop. Iterate until the figure communicates the scientific result clearly. Use a separate visual reviewer only for complex or consequential figures.
- Use validated data for quantitative plots. Choose suitable software (R or Python preferred), retain the plotting script, input provenance, transformations, units and statistical definitions. Treat generative illustrations as conceptual, never as observed data.
- Retrieve approved user plotting preferences and R theme templates; review template code before use. Apply the target journal's requirements when specified; otherwise use the following Nature-inspired defaults.

## Publication style

Reference: [Nature research figure guide: Preparing figures](https://research-figure-guide.nature.com/figures/preparing-figures-our-specifications/).

- Plan panels at their final publication dimensions. Show axis lines and ticks where appropriate; include measurement units in parentheses. Use a clean background and omit unnecessary grids, decoration, shadows and patterned fills.
- Default to Okabe-Ito for categories and viridis/cividis for ordered values. Distinguish groups using contrast, markers, line styles or labels in addition to hue. Keep label and legend text neutral; use keys or leader lines to identify colored elements.
- Use Arial or Helvetica, with ordinary figure text 5-7 pt at final size (prefer 6-7 pt). Label panels a, b, c, etc. in upright bold 8 pt. Use suitable Greek glyphs; use monospaced Courier for amino-acid sequences in one-letter notation. Verify font availability and report any substitution.
- Work in RGB. Preserve original scientific images and document image processing. Keep calibrated scale bars and their labels independently editable; do not bake them into the pixels.

## Export and final review

- **Prefer editable vector PDF as the primary final figure format.** Keep text, labels, lines, arrows and scale bars editable; embed fonts rather than converting text to outlines. In Matplotlib set `pdf.fonttype = 42`; in R use a suitable font-embedding PDF device (e.g. `cairo_pdf` when available).
- Retain raster content when scientifically appropriate, aiming for at least 450 dpi at the final placed size for Nature submissions. Photographs must meet the 300 dpi minimum; never upscale low-resolution source images to disguise missing detail.
- Supply a 450 dpi PNG preview when useful or requested. Export EPS, TIFF, SVG or other formats only when the journal, user or downstream workflow requires them. Do not replace the preferred PDF with a raster screenshot.
- Inspect the rendered output at final size: check label sizes, units, contrast, tick marks, legend clarity, panel order, overlap, clipping, image resolution, editable text and embedded fonts. Where available, verify PDF dimensions, fonts and image resolution with existing inspection tools. Report unresolved deviations instead of claiming compliance without evidence.
