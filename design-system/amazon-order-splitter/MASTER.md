# Amazon Order Splitter design system

Visual baseline for the local web app. See the [workspace design](pages/workspace.md) for the layout and interaction decisions.

## Direction

Use a compact, light ledger for deliberate manual work. Give item names and numbers stable columns. Use a thin divider between rows and reserve raised surfaces for editors. Make the next action obvious at each step.

The UI/UX Pro Max search for a desktop data dashboard favored a functional grid, high contrast, moderate density, and explicit filters. This design adapts those findings to the existing plain HTML, CSS, and JavaScript app and its local assets.

## Visual tokens

| Role | Value | Use |
| --- | --- | --- |
| Canvas | `#F6F0E6` | Page background |
| Surface | `#FFFCF8` | Item list, people totals, and editors |
| Raised surface | `#F8F3EA` | Secondary surfaces |
| Ink | `#28241D` | Item titles, amounts, and headings |
| Muted ink | `#5C5148` | Dates, category paths, and supporting values |
| Action | `#70462B` with `#FFFCF8` | Primary action |
| Selection | `#F1E3D7` | Active view and selected controls |
| Focus | `#305D77` | Visible 2 px outline with a 3 px offset |
| Divider | `#DFD5C7` | Quiet row and section boundaries |
| Control border | `#867667` | Inputs and controls where the boundary conveys affordance |
| Success | `#266044` on `#E5F3E7` | Successful sync and saved changes |
| Warning | `#714600` on `#FFF0D3` | Expected credits and items requiring attention |
| Error | `#8C2D36` on `#FBE9E8` | Failed actions and invalid fields |

Calculated contrast on the paper surface is 15.09:1 for primary text and 4.28:1 for the input border. Muted text has 6.80:1 contrast on the canvas. The walnut primary action and paper text have 7.90:1 contrast. Success, warning, and error labels reach at least 6.45:1 on their tints.

## Type, spacing, and states

- Use Georgia for page and batch headings and the system sans serif for body text and inputs. Use 14 px for secondary row details. Align currency with tabular figures and show the sign on any credit adjustment.
- Use a 4, 8, 12, 16, 24, and 32 px spacing scale. Size compact controls for comfortable focus and click targets. At narrow widths use 44 px targets for item actions and form controls.
- Use short labels alongside status color. Keep Amazon retrieval status (**Synced**, **Partial sync**, **Sync issue**) separate from assignment and financial review.
- Show items that need assignment first in Order and Category. Keep completed assignments and canceled items in separate sections below. Keep Category groups collapsible and open relevant sections for search matches. Put selection controls with their sections and show counts for all matching items in each section.
- Give each screen a clear primary action and keep secondary buttons quiet. Use the Saved batches landing page for direct access to existing work or starting a new batch.
- Render long Order lists in portions and offer **Load more** at the end of the rendered rows. When Amazon updates an amount, refresh that item and the relevant totals while retaining focus, scroll, and open sections.
- Use visible focus rings, visible field labels, and an inline explanation beside invalid fields. For custom splits, show the remaining dollars or units as the user enters amounts. Apply reduced motion preferences to transitions.

## Responsive layout

Use a wide item ledger and a narrow totals rail on desktop. At narrower widths, use the same item content in stacked rows, with **Assign** and **Review & export** reachable above the list. Keep the meaningful information in reading order and allow long order references and category names to wrap.
