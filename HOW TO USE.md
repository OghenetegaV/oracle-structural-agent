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

## The seven steps

### 1. Drawing
Drop a `.dwg` or `.dxf` onto the page, or pick one from **Recent drawings**. Drawings you have already worked on say **GA in progress**: click Continue to carry on where you stopped.

To **delete a project**, click the bin beside it. **Delete the project** removes everything Studio made for that drawing (GA, design, STAAD files, details, exports) and keeps the drawing so you can start again; **Project and drawing file** removes the drawing too. This cannot be undone.

If the drawing is **already a structural GA** (views titled General Arrangement, column and beam layers, no walls), Studio says so and asks what you want:

- **Use this GA**: Studio reads its grid, levels, columns, beams, slabs, voids and staircases and takes you to the GA step. Each GA view becomes a framing level named in the drawing's own words (FIRST FLOOR, PENT FLOOR, ROOF). Slab is read wherever beams close an area; where the GA labels its panels (PANEL 1, PANEL 2...), only labelled areas are slab, so a pergola framed by beams stays open. An area crossed with an X or marked VOID is a **void**; one with a staircase drawn in it, or marked STAIR, is a **stairwell** (and goes to the staircase design). On a roof an X just means no slab. A beam drawn off the grid gets a **grid line of its own**, named after the line before it ("15a"), so it is read and designed like any other; rename or delete the line on the Grid step. The Assistant tab then lists the lines added and what to check: short beams off the grid that frame into nothing (with where they are, e.g. "a 1.1 m beam 514 mm below grid 22``"), labelled areas left open, and anything odd about the grid.
- **Create a new GA**: Studio treats the drawing as architecture and you carry on to Plans as usual.

Studio asks only once per drawing. If it did not spot that your drawing is a GA, use **This drawing is already a GA: import it** on the Plans step, or **Import GA from the drawing** on the GA step, at any time (Undo brings back the layout you had).

### 2. Plans
Studio shows the whole sheet and ticks the main floor plans it found (it leaves out blow-ups, furniture plans, elevations and sections). Tick or untick views, or click them on the sheet, and use the arrows to put the floors in order from bottom to top. To **rename** a view, click the pencil beside its name (or double-click the name), type, and press Enter; a name that says the floor ("Second floor plan") also tells Studio which level it is. The drawing's own title is shown underneath.

Each ticked floor gets its own **framing level**. Its columns rise through that floor, and its beams and slab make the floor above. So the ground floor plan carries the **first floor framing**, and the top floor carries the **roof framing**. The roof plan is shown to Claude so it knows the roof shape.

The grid card tells you whether the structural grid was read from the drawing or had to be worked out from the walls. Everything Claude places snaps to this grid. Studio reads each line's label from its bubble, even when a bubble has been nudged off its line; lines with no bubble are left out unless beams run along them, and anything it had to decide (two bubbles that disagree, two lines only a few mm apart) is listed so you can check it.

### 3. General arrangement
The first time, press **Generate the GA**. You can tell Claude anything first ("keep spans under 6 m", "the courtyard stays open"). It usually takes 2 to 6 minutes, and you can watch Claude's reasoning as it works. Tick **Take extra care** for a slower, more careful pass.

When it's done:

- **Claude's scheme** (Assistant tab) explains the layout and what it was unsure about.
- **Checks** lists what Oracle found wrong or worth a look: beams with nothing to sit on, long spans, columns standing in rooms or stairs, walls above with no beam under them, columns with nothing below. Short beams that run out from a column to a free end are recognised as **cantilevers** (a note, not an error); a beam resting on a cantilever's tip, or a corner held only by beams, is a warning to check. Click one to jump to it on the drawing.
- **Schedule** lists every column, beam and slab panel with its size. Click a row to find it.
- **Details** shows the selected element: why Claude put it there, its span or load, and its size, which you can change.

Changing the GA by hand (keyboard shortcut in brackets):

| Tool | What it does |
|---|---|
| **Select** (V) | Click anything to see its details. Drag to pan, scroll to zoom, double-click to fit. |
| **Column** (C) | Click a grid intersection to add or remove a column. |
| **Beam** (B) | Click a grid segment to add or remove a beam, or drag from one intersection to another along a grid line. |
| **Slab** (S) | Click a bay to add or remove slab, or drag across several bays. |
| **Grid** (G) | **Add** a grid line: click where it should go (Osnap picks wall ends and midpoints), choose vertical or horizontal, set its distance from any grid line (e.g. 1 500 mm right of 3) and, if you like, its label (else 3a). Beams and slabs it crosses are split at it. **Rename or delete** any grid line, from the drawing or your own: click the line or its bubble. Everything on a renamed line follows it; a delete is refused while a column stands on the line. Undo works too. |
| **Erase** (E) | Click a column, beam, slab, void or stairwell to remove it. |
| **Measure** (M) | Click two points to get the distance, with Δx and Δy. Hold Shift to keep the line straight; Esc clears it. |
| **Osnap** (F3) | Turns object snap on or off: grid intersections (cross), column centres (circle), wall, door, window and stair ends (square) and midpoints (triangle). Used by Measure and when placing a grid line. |

**Voids and stairwells** show as crossed bays labelled VOID (grey) or STAIR (orange). Select a slab panel and use **Mark as void** or **Mark as stair** to make one; select a void or stairwell to switch it, fill it with slab, or clear it.

Grid-to-grid dimensions (bay by bay, and overall) run along the top and left of the plan, and are in the exported DXF and pictures too. Use the **Show** list on the left to turn off anything you don't need, including the architecture itself, the dimensions and the room names.

**Ctrl+Z** undoes and **Ctrl+Y** redoes (Claude's changes too). Keys **1**, **2**… switch levels. **Delete** removes the selected element.

Or ask Claude in the Assistant tab, in plain words: "remove the column at N/6", "add beams under all the walls above", "why is there a column at D/3?". It changes the GA (you can undo it) and tells you what it did and why.

#### The roof
The roof is framed economically, by the office's rules, and not by Claude directly:

1. Perimeter beams all round the roof, with the perimeter columns of the floor below carried up to them.
2. The direction the water flows, read from the architect's roof plan. Claude reads it when it lays out the GA, one zone per flow direction or pitch.
3. The walls perpendicular to the flow carry the roof.
4. Wherever two of those walls are more than 6 m apart, a beam goes in between, with columns to carry it. If there is no grid line in the gap, Studio adds one (for example **1a**). Those columns go only where the floor below has a beam or column, and in a wall where possible.

Select the **Roof framing** level to see the flow zones, drawn on the plan with purple arrows. You can change a zone's direction, remove a zone, or add one (two grid intersections and a direction), then press **Frame the roof by the rules**. **Ask Claude to read the roof plan** reads the flow again. On the Design step, each support carries the roof over half the gap to its neighbours; a wall passes its share to the floor beam under it.

These rules are also written in `oracle/studio/prompts/ga_engineer.md` under "The roof".

### 4. 3D model
The whole structure in 3D, built from the GA and the design's own numbers, so it matches the plans exactly:

- the columns, beams and slabs of every level, at their sizes and levels;
- the walls (see-through), standing on their strips;
- the staircases, with every step, the waist, the landings and any winders;
- the foundations Studio designed: pads, combined footings, strips, strap and ground beams, the raft or the pile caps and piles;
- the ground floor slab.

The foundations appear once the Design step has run, because they come from STAAD's support reactions.

**Moving round:**
- drag to orbit;
- right-drag (or Shift-drag) to pan;
- wheel to zoom towards the pointer;
- double-click a member to zoom to it.

Hover over anything to see what it is and how long it is: a beam's span, a column's height, a wall's length, a slab's spans, a bar's cutting length.

**Making room.** Drag the edge of the view to make either side panel wider or narrower. Double-click the edge, or press the arrow on it, to hide that panel; the arrow brings it back. **Immersive** (the corners button, or the **I** key) hides both panels and gives the model the whole window. Your layout is remembered.

**3D**, **Plan**, **Front** and **Side** on the toolbar give the standard views. The camera button saves the view as a picture.

On the left:
- untick element types (walls, foundations, the ground floor slab and so on) to see what is behind them;
- show the levels **up to** one floor;
- colour by element, by **design** (green passes, red fails, grey not designed yet) or by level.

**Changing the structure from the 3D model.** Click any member to see it on the right, with its design results.

- **Columns, beams, slabs:** change the size or remove them.
- **A first-floor beam:** say whether a wall stands under it.
- **A stair:** change its structural scheme.
- **A footing:** change the foundation system.

The **Column**, **Beam** and **Slab** tools add or remove members on the level ticked on the left: click a grid intersection, a grid segment or a bay. These are the same edits as on the General arrangement step, so the plans, the 3D model and the drawings always agree, and Undo works across them. A member resized since the design ran is shown grey until you run the design again. Piles are drawn 6 m long; their real length comes from the site investigation.

**Reinforcement in 3D.** Once the detail drawings are made (Details step), tick **Show the bars of the detail drawings**. Every bar of every drawing appears in place:
- the beams' bars and links;
- the columns' starters, main bars (cranked at each lap) and links;
- the slabs' mats with their bent ends;
- the staircases' bars;
- the foundations' mats, strip and ground beam bars.

The bars are the drawings' own, not drawn again. Bends are at the BS 8666 minimum radius, and the bars sit at the drawing's spacing and cover. So the 3D bars, the drawings and the bar schedules agree bar for bar. Click any bar to see its schedule entry: mark, drawing, size, shape code and dimensions, cutting length, number and weight. Click a concrete member and press **Its bars only** to look at one member's cage. The concrete turns see-through so the bars show (untick it to see the concrete solid). You can colour the bars by size, by layer (bottom, top, links) or by element.

If you change the GA or run the design again after making the drawings, Studio says so: make the drawings again to see the bars as they now are.

**Bar clashes.** Each time the drawings are made, Studio checks every bar against every other. It lists the places where two bars would occupy the same space: centre lines closer than three quarters of their radii.
- Bars that only touch as they should are not clashes: a link on its bars, laps side by side, the layers of a mat, a cranked lap.
- Typical clashes are beam bars meeting column bars in a joint, and the top bars of two beams crossing at a corner.

Click a clash to fly to it, with the two bars highlighted (orange and blue). Each one is a place the detailing needs a decision before the steel fixer meets it on site.

### 5. Design (STAAD.Pro and BS 8110)
Check the **design basis** on the left: concrete and steel grades, covers, floor-to-floor heights, how deep the foundations are, and the loads (finishes, partitions, imposed, roof, walls). It is saved as you type.

Press **Analyse in STAAD and design**. Oracle writes the STAAD.Pro model from your GA:
- every column and beam;
- the slabs as **plates** (a mesh of about 1 m squares joined to the beams), loaded with their finishes, partitions and imposed load as pressures, plus their own weight;
- **pinned foundations**;
- beams **pinned at their discontinuous ends** and continuous over interior supports;
- eccentric columns with **member offsets**;
- the walls of the floor above on the beams under them, and the roof;
- **pattern loading** (BS 8110 cl 3.2.1.2.2): all bays loaded, plus alternate bays across x, across y and chequerboards at 1.4Gk + 1.6Qk with the others at 1.0Gk. Every beam and column is designed for the envelope, and each beam's calculation says which arrangement governed.

**Imposed loads by use.** Each slab panel's imposed load comes from what the floor is used for (BS 6399-1 Table 1). Oracle reads it from the room names on the architectural plan of that floor:

| Use | kN/m² |
| --- | --- |
| Bedrooms, dormitories | 1.5 |
| Toilets, bathrooms, "Conv." | 2.0 |
| Offices, porter's office | 2.5 |
| Corridors, foyers, porches, stairs | 3.0 |
| Common rooms, lounges, kitchens | 3.0 |
| Stores | 5.0 |
| Plant | 7.5 |

A panel covering several uses gets the heaviest. A room's name is usually written once, so a panel with no name inside it takes the nearest name it can "see" without crossing a wall; these are marked *nearby* for you to check. Click a slab to see its use and where it came from, and change it with the **Use** list. Turn on **Imposed loads by use** in the layer list to colour the slabs by use and show each panel's load. STAAD.Pro's engine analyses it in the background (you do not need to open STAAD), and Oracle designs every beam and column to BS 8110 from the results.

- The tables show each member's forces, bars, links and whether it passes. Click one to see the calculation clause by clause, with the bending moment diagram for beams.
- **After every design, the GA is updated.** Any member that fails gets the next standard section, and any slab that needs to be thicker gets that thickness. Oracle then analyses again, until nothing changes (at most six rounds). The page lists what changed, and Undo takes it back.
- **Open in STAAD.Pro** opens the same model in the STAAD program if you want to look at it there; **Download .std** saves the STAAD input file.

STAAD.Pro V8i cannot do BS 8110 concrete design in the background, so the design (and the bar choices the detail drawings need) is Oracle's. Pattern loading and wind are not included yet.

**Staircases.** On the Staircases tab each stair type shows what Studio read from the plan (the kind of stair, its flights and winders), its design flight by flight, and its **structural scheme**, which you can change there:
- flights span along with their landings, to the blockwalls under the landings (the office's default);
- landings span across on their side walls;
- flights span across between walls;
- or the steps cantilever from a wall.

The stair is redesigned at once (no STAAD run needed). Make the details again to draw it.

**Foundations.** The Footings tab shows the foundation Studio chose and why, then every footing with its calculation. Studio follows the office's order:
1. a **square pad** under every column, with a **plain strip footing** (675 × 225) under every ground-floor wall;
2. a **rectangular pad** where a square one would come within 300 mm of a neighbour one way;
3. a **combined footing** (square or rectangular, whichever is smaller) where pads still crowd one another;
4. a **raft** where the footings would cover more than half the building (thickened under the columns where punching needs it);
5. **piles with pile caps** where even a raft would press the ground harder than it can take.

The card at the top of the tab holds your choices, and the foundation is redesigned at once (no STAAD run needed):
- **The system.** Let Studio choose, or fix it yourself: pads, raft or piles.
- **Site boundary.** Tick the grid lines on the boundary. Columns on them get a pad flush with their outer face, strapped to the next column in (a **strap footing**, with the strap beam designed and drawn).
- **Walls under the first-floor beams.** The office's rule is a wall, and a strip, under every first-floor beam. Untick a beam with no wall under it and its strip goes. This works the same whether you started from the architecture or from a GA.

For piles, set the pile diameter and the working load of one pile (from the site investigation) in the design basis under **Soil**. Caps on one or two piles are tied to their neighbours with ground beams. A column that needs more than 25 piles is reported to you.

### 6. Details (the detail drawings)
The Details step makes the whole drawing set on your office's A3 sheet: the **starter pages** (S-001: the drawing list, and your general note exactly as your office writes it), the **general arrangement** of every level (S-010), and the foundation, column, staircase, slab and beam details. In each DXF every sheet is a layout (a tab at the bottom in AutoCAD) with your title block and a viewport onto the full-size drawing in model space; the scale on each sheet is its A3 scale (1:100 for the detail sheets).

Fill in the **Title block** card. It holds the project title, location, project code, and who drew, checked and approved the drawings, with dates, and appears on every sheet. You can change it at any time, even while the drawings are being made: the drawings already made take the change at once, on every sheet, without being remade. The company and client logo boxes are left empty for you to fill in on the drawing.

Levels on the column and staircase drawings are from natural ground (NGL +0.00), with the ground floor slab at the DPC. Set how far the ground floor is above natural ground on the Design step (**Ground floor (DPC) above natural ground**, 0.60 m unless changed).

Press **Make the detail drawings**. From the Design step's results, Oracle designs what STAAD does not:
- the foundations, from the support reactions and the soil's bearing pressure (as chosen on the Footings tab);
- every slab panel, with the BS 8110 Table 3.14 and 3.12 coefficients;
- the staircases, read from the plans: straight, dog-leg, quarter-turn, three-flight, round a spine wall, with landings or winders. A stair that cannot be read is laid out as the office's dog-leg, and a spiral stair is reported for specialist design.

It then details every member to BS 8110, BS 8666 and the Standard Method of Detailing:

| Drawing | What it shows |
| --- | --- |
| S-101 Foundations | As your office's foundation drawing: the FOUNDATION LAYOUT (every pad with its base type BT1, BT2 … and size, the strips with their walls, the ground floor slab's mesh, any combined footings, strap and ground beams, raft or pile caps); SECTION A-A through each strip type; each base type in plan and section ("BASE TYPE 1, 6 No thus"); and the PAD FOOTINGS QUANTITY table |
| S-201, S-202 … Beams | One drawing per floor. Every continuous beam in elevation with its support bars, hangers, bottom bars and link zones, and its sections. Identical beams are drawn once and the others listed as similar |
| S-301 Columns | Column types from footing to roof: elevations with kickers, laps and link zones, and a section of every storey |
| S-401, S-402 … Slabs | One drawing per floor: the bottom and top reinforcement plan, typical support details, and a schedule of the panels with their design |
| S-501 Staircases | For each stair type: its arrangement and reinforcement plans as drawn, a section along every flight (and across it where it spans across), and the quantity table |

Every drawing has its notes, title block and **bar bending schedule** (on the drawing and as a CSV for Excel). Pick a drawing to page through its sheets (the first view of a sheet takes a few seconds to draw). Download each DXF and schedule, or everything in one **ZIP**.

**Notes for the engineer** list anything to act on, for example a slab that needs more than the GA's thickness (it is detailed at the thickness that works; change the GA to match). If you change the GA after designing, the Details step asks you to run the design again first, so the drawings always match the design.

How each drawing is made is written down in plain English in `oracle/studio/skills/` (one folder per drawing: `beam-detailing`, `column-detailing`, `slab-detailing`, `staircase-detailing`, `foundation-detailing`). The rules there are the ones the code follows.

### 7. Export
- **GA drawing (DXF)**: every framing level side by side on standard `S-` layers (grid, columns, beams with tags, slab panels, titles and a schedule), with the architecture as a faded underlay if you want it.
- **Pictures (PNG)** of each level, to share or mark up.
- **Schedule (CSV)** of every element, for Excel.
- **Design calculations (PDF)** for approval. Press **Make the calculation sheets**. Studio writes the calculations of the last design run as A4 calculation sheets in the standard form.

  Every sheet has:
  - a heading block: project, job number, part of the structure, sheet n of N, made by, checked by, dates;
  - three columns: **Ref** (the BS 8110 clause or table), **Calculations**, and **Output** (the bars provided, and OK or NOT OK where a value is checked against its limit).

  The set, in order:
  - the cover, with the client, the responsible engineer, their COREN registration number, and a box for the seal and signature;
  - the contents;
  - the design basis: codes, materials, covers, assumptions;
  - the loads;
  - the analysis: the STAAD.Pro model, its notes and every support reaction;
  - every slab panel, beam, column, footing and staircase, each ending with what is adopted. Each has its sketch, drawn to scale from the design: a beam's supports as analysed (pinned, continuous or built in) with its bending moment envelope and shear from STAAD; a column's section with its bars and forces; a slab panel's spans and bars; a pad in plan and section with its load and ground pressure; each stair flight's profile and span. Each framing level also has a key plan showing where every member named in the calculations is;
  - the working typeset as mathematics: symbols with their subscripts, fractions stacked, units upright;
  - the beam and column schedules;
  - the STAAD.Pro input as an appendix.

  Fill in the client, responsible engineer and COREN number in the title block on the Details step. The sheets use the same project title, job number and names as the drawings.

  **Approval-ready only when the design is.** If any member fails, or the GA has changed since the design ran, every sheet is marked **NOT FOR APPROVAL** and the cover lists the failing members. Run the design again until everything passes, then make the sheets again.

  **Before you sign.** The sheets state the assumptions you must confirm in highlighted boxes:
  - that the structure is braced (no wind load is analysed);
  - the covers for the exposure and fire rating;
  - any load the STAAD model could not place.

## About the sizes

Every member starts at the standard initial size: **columns 225 × 225, beams 225 × 450, roof beams 225 × 300, slabs 150 mm**. These go into STAAD.Pro, and the BS 8110 design on the Design step confirms them or enlarges them, always to the office's standard sections:

- **Beams:**
  - depths 300, 450, 600 or 750 mm, and 900 only where nothing shallower works;
  - widths 225, 250, 300 or 350 mm;
  - a beam is made deeper first, and wider only when no depth up to 750 will do.
- **Columns:**
  - 225 × 225, then 225 × 300, 225 × 350, 225 × 450;
  - then wider: 250, 300, 350, 400, 450 …, with the length growing in 50 mm steps (600, 650, 700 …);
  - never longer than four times the width, because that is a wall, not a column (BS 8110 cl 1.2.4.1).

  A rectangular column lies **along its wall**. Where it is longer than the wall is thick, or stands at a wall end or corner, it moves off the grid so its faces line up with the wall: an **eccentric column**. The drawing shows it where it really is, and STAAD models the offset.

The size boxes (click a member) offer only these sections. Every size says who set it: the initial size, the design, or you (sizes changed by the design or by you show in blue in the Schedule).

## The office's bars

| Member | Longitudinal / main bars | Links / spacing |
| --- | --- | --- |
| Beams | Y16, Y20, Y25 only, with at least 100 mm² more than required | R10, never closer than 175 mm |
| Columns | Y16, Y20, Y25 only | R10, never closer than 175 mm |
| Slabs | Y10, Y12 at 200, 175, 150 or 125 mm | |
| Stairs | Y12, Y16, Y20 at 200, 175 or 150 mm; waist 150, then 175, then 200 mm | |
| Pad footings | U-bars, Y10, Y12 (Y16 if needed) at 200 mm, then 175, 150 or 125 each way; square from 1000 mm in 50 mm steps (rectangular where a square would crowd a neighbour); 300 mm deep, deeper in 50 mm steps only if needed | |
| Strip footings | 675 × 225 plain concrete, wider (and reinforced beyond 450 mm deep) only where the soil needs it | |
| Ground beams (straps, ties) | 225 wide, from 450 deep; Y12 to Y25 | R10 |

When a member needs more than these give (closer links, heavier bars), it is made bigger instead. When no standard section works at all, Oracle **asks you** on the Design step instead of deciding. For a beam whose shear would need links closer than 175 mm even at 350 × 900, the choices are:
- allow R10 at 150 mm for that beam (it tells you the section the beam would then be);
- change the GA;
- leave it failing for now.

Your answer is kept with the project.

## Where things are saved

- `projects/<drawing name>.studio.json`: your GA, saved automatically after every change. Open the same drawing again to carry on.
- `projects/exports/`: the DXF files you exported.
- `projects/details/<drawing name>/`: the detail drawings (DXF), their bar bending schedules (CSV), the sheet previews and the ZIP.
- `projects/staad/<drawing name>/`: the STAAD.Pro model and its results.
- `input_dwgs/uploads/`: drawings you dropped onto the page.
- `.env`: your API key. Never share this file, and delete it before giving the Oracle folder to someone else. They should use their own key.

## Adapting Claude to your office

Claude's engineering guidance is in `oracle/studio/prompts/ga_engineer.md`: wall types, preferred spans, beams under walls, roof framing, and so on. It is plain English, so you can edit it to match how your office works, and Studio uses it from the next GA you generate.

## The classic wizard

The earlier step-by-step wizard (STAAD.Pro analysis, member design, detailing) is still there. Double-click **`Launch Oracle (classic wizard).bat`**. Its member design is written by Claude and is **not checked by any calculation**, so treat its sizes and reinforcement as unverified. STAAD.Pro needs a 32-bit Python 3.11 at `C:\Python311-32` with `pywin32`; without it the wizard uses a quick estimate.

## If something goes wrong

Studio explains errors in plain words at the bottom right of the page. If the page itself looks broken, keep the black Studio window open, take a screenshot of it and of the page, and report both.


## Dark mode

The moon button in the top bar switches Studio to dark (the sun button switches back). Studio remembers your choice on this computer; until you choose, it follows Windows' own setting. The drawing sheets stay white, as they print.
