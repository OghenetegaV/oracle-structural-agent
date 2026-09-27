# How to use Oracle

Oracle Studio turns an architect's DWG or DXF into a structural **General Arrangement (GA)**: the grid, columns, beams and slab panels for every floor, with preliminary sizes and a list of things to check. Claude lays it out the way an engineer would sketch it over the plans, and you review and adjust it before exporting a GA drawing for AutoCAD.

## Before you start (once per computer)

1. **Python 3.11 or newer.** Open PowerShell and type `python --version`. If there's no version number, install Python from [python.org](https://www.python.org/downloads/) and tick "Add python.exe to PATH".
2. **Oracle's packages.** Open PowerShell in the Oracle folder and run:
   ```
   pip install -r requirements.txt
   ```
3. **The free [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter)**, if your drawings are `.dwg`. With `.dxf` you don't need it.
4. **An Anthropic API key** from [console.anthropic.com](https://console.anthropic.com/). Studio asks for it on first run.

## Starting Studio

Double-click **`Launch Oracle.bat`**. A small black window opens (keep it open while you work; close it to stop Studio), and Studio opens in your web browser. Everything runs on your computer. The only thing sent over the internet is what Claude is asked, when you ask it.

The first time, a short animated tour shows how Studio works. Reopen it any time with the **?** button at the top right (or the **?** key).

The first time, the home screen shows **Connect Claude**. Paste your API key and press Connect. Studio checks it with Anthropic, then saves it in the `.env` file in the Oracle folder.

## The four steps

### 1. Drawing
Drop a `.dwg` or `.dxf` onto the page, or pick one from **Recent drawings**. Drawings you have already worked on say **GA in progress**: click Continue to carry on where you stopped.

### 2. Plans
Studio shows the whole sheet and ticks the main floor plans it found (it leaves out blow-ups, furniture plans, elevations and sections). Tick or untick views, or click them on the sheet, and use the arrows to put the floors in order from bottom to top.

Each ticked floor gets its own **framing level**. Its columns rise through that floor, and its beams and slab make the floor above. So the ground floor plan carries the **first floor framing**, and the top floor carries the **roof framing**. The roof plan is shown to Claude so it knows the roof shape.

The grid card tells you whether the structural grid was read from the drawing or had to be worked out from the walls. Everything Claude places snaps to this grid.

### 3. General arrangement
The first time, press **Generate the GA**. You can tell Claude anything first ("keep spans under 6 m", "the courtyard stays open"). It usually takes 2 to 6 minutes, and you can watch Claude's reasoning as it works. Tick **Take extra care** for a slower, more careful pass.

When it's done:

- **Claude's scheme** (Assistant tab) explains the layout and what it was unsure about.
- **Checks** lists what Oracle found wrong or worth a look: beams with nothing to sit on, long spans, columns standing in rooms or stairs, walls above with no beam under them, columns with nothing below. Click one to jump to it on the drawing.
- **Schedule** lists every column, beam and slab panel with its size. Click a row to find it.
- **Details** shows the selected element: why Claude put it there, its span or load, and its size, which you can change.

Changing the GA by hand (keyboard shortcut in brackets):

| Tool | What it does |
|---|---|
| **Select** (V) | Click anything to see its details. Drag to pan, scroll to zoom, double-click to fit. |
| **Column** (C) | Click a grid intersection to add or remove a column. |
| **Beam** (B) | Click a grid segment to add or remove a beam, or drag from one intersection to another along a grid line. |
| **Slab** (S) | Click a bay to add or remove slab, or drag across several bays. |
| **Erase** (E) | Click a column, beam or slab to remove it. |
| **Measure** (M) | Click two points to get the distance, with Δx and Δy. It snaps to grid intersections, columns and wall corners; hold Shift to keep the line straight; Esc clears it. |

Grid-to-grid dimensions (bay by bay, and overall) run along the top and left of the plan, and are in the exported DXF and pictures too. Use the **Show** list on the left to turn off anything you don't need, including the architecture itself, the dimensions and the room names.

**Ctrl+Z** undoes and **Ctrl+Y** redoes (Claude's changes too). Keys **1**, **2**… switch levels. **Delete** removes the selected element.

Or ask Claude in the Assistant tab, in plain words: "remove the column at N/6", "add beams under all the walls above", "why is there a column at D/3?". It changes the GA (you can undo it) and tells you what it did and why.

### 4. Export
- **GA drawing (DXF)**: every framing level side by side on standard `S-` layers (grid, columns, beams with tags, slab panels, titles and a schedule), with the architecture as a faded underlay if you want it.
- **Pictures (PNG)** of each level, to share or mark up.
- **Schedule (CSV)** of every element, for Excel.

## About the sizes

Studio's sizes are **preliminary**, for scheming: beam depths from BS 8110 span/depth rules of thumb, slab thickness from the short span, and column sizes from a tributary load of 12 kN/m² per floor. They are not a design. Every element says whether its size came from the rule or from you.

## Where things are saved

- `projects/<drawing name>.studio.json`: your GA, saved automatically after every change. Open the same drawing again to carry on.
- `projects/exports/`: the DXF files you exported.
- `input_dwgs/uploads/`: drawings you dropped onto the page.
- `.env`: your API key. Never share this file, and delete it before giving the Oracle folder to someone else. They should use their own key.

## Adapting Claude to your office

Claude's engineering guidance is in `oracle/studio/prompts/ga_engineer.md`: wall types, preferred spans, beams under walls, roof framing, and so on. It is plain English, so you can edit it to match how your office works, and Studio uses it from the next GA you generate.

## The classic wizard

The earlier step-by-step wizard (STAAD.Pro analysis, member design, detailing) is still there. Double-click **`Launch Oracle (classic wizard).bat`**. Its member design is written by Claude and is **not checked by any calculation**, so treat its sizes and reinforcement as unverified. STAAD.Pro needs a 32-bit Python 3.11 at `C:\Python311-32` with `pywin32`; without it the wizard uses a quick estimate.

## If something goes wrong

Studio explains errors in plain words at the bottom right of the page. If the page itself looks broken, keep the black Studio window open, take a screenshot of it and of the page, and report both.
