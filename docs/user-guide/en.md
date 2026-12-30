# Fulfilment — User guide

## Part 1 — Daily work

### 1. What Fulfilment does

Fulfilment checks the day's Shopify orders against the warehouse stock. It shows which orders can ship complete. Then it makes the packing lists and stock exports for the client. **Packing Tool** packs those lists.

A normal day:

1. Get the Shopify orders export and the warehouse stock export. Both are CSV files.
2. Start the app and look at **Today** (sections 2 and 3).
3. Choose the client (section 4).
4. Start a session and load the two files (section 5).
5. Run the analysis (section 6).
6. Check the results (section 7).
7. Export the packing lists and stock exports (section 8).
8. Packers open the packing lists in Packing Tool.
9. Stamp the courier labels and print barcode labels (section 14).
10. Close what is finished (sections 3 and 12).

### 2. Start the app

1. Open **Fulfilment Tool**.
2. Look at the bottom of the left sidebar. **Server connected** means this PC can reach the server. If it says **Server unreachable**, see section 16.
3. To change the language, click **EN** or **BG** at the bottom of the sidebar. To switch the theme, click the sun or moon icon beside them.
4. Click ⋯ at the top right. The menu has **Client settings** and **Shops…** for the chosen client, then **User guide**, **Keyboard shortcuts…**, **Server connection…** and **Check for updates…** (with this PC's version).

![Setup with client ALMA chosen and no session open](img/en/start.png)

![The ⋯ menu open, with User guide, Server connection, Check for updates and Keyboard shortcuts](img/en/language.png)

#### Update the app

1. When a new version exists, the sidebar shows **Update to** with the version number. Click it.
2. Read the question and click **Update and restart**. The app downloads the update, closes and starts again.

Update all PCs on the same day. If the app says it runs from the server, close it on every PC first.

### 3. Today: every client's open sessions

The app opens on **Today**. It needs no client chosen. It has one row for every client: the client's name, its shops' numbers and its open sessions. Clients with a session that waits for you come first, then the others by name. In a narrow window the shop numbers stand under the client's name.

![The Today page listing open sessions with their stage and next step](img/en/today.png)

| Stage | Button | What it does |
|---|---|---|
| Loaded | **Run analysis** | Opens the session on Setup. It does not start the run. |
| Analysed | **Export packing lists** | Opens the session's results with the **Export** panel open. |
| Packed | **Add tracking** | Opens the session in Tools. |
| Paused, Stale, Incomplete | **Open session** | Opens the session. |
| Packing | none | Shows how many orders are packed. |

- A client with nothing open says **No open session**. **New session** on that row starts one for that client.
- A Packed row where only some orders have a tracking number names the ones without it, such as **No tracking: #1042**. Point at the line to see all of them.
- **Close**, on a Packed or Analysed session, finishes it with no next step: for a courier whose tracking the app cannot read, or a session that does not need Packing Tool. **Undo** on the message puts it back, and so does **Status**, **Active** in Browse.
- A button switches to the session's client for you.
- **Refresh** (F5) reads the server again. Ctrl+0 comes back to Today.
- A session with nothing new for 14 days is not listed. The line **Older open sessions:** at the bottom counts them for each client; click a name to see them in **Browse**.
- **Finished in the last 2 days**, at the bottom of the list, opens the shipped and closed sessions.
- **CLIENT_… could not be read** means that client's folder didn't answer. The other clients are still shown.
- If the server can't be reached, the last rows stay and their buttons are off.

The **Shops** numbers on a client's row are described in section 10.

### 4. Choose a client

Each session, stock file and report belongs to one client.

1. Click the client name at the top left.
2. To find a client, type in **Filter clients**.
3. Click the client you need.

![The client menu open, listing the clients with Refresh clients, New client… and Manage clients… below](img/en/client-menu.png)

### 5. Start a session and load the files

A session holds one day's orders for one client.

1. Click **New session**. The new session has today's date in its name, for example `2026-10-16_4`.
2. If Setup shows **Newest in Downloads** on the empty **Orders file** card, click **Use** to load that export. Or, in **Orders file**, drop the Shopify orders export on the box. You can also click **Choose file…**. To merge several CSV files into one input, click **Choose folder…**.
3. In **Stock file**, do the same with the warehouse stock export. Leave it empty if you want the stock from the last run. When **Inventory memory** is **On**, a run with no stock file starts from the stock the last run left. A stock file you load is always used as it is.
4. Choose **Allocation strategy**:
    - **Oldest first** fills strictly by order date. No order waits behind a newer one. More orders may be part-filled.
    - **Multi-item first** fills orders that can go out whole before partial ones. A few old orders may wait longer for stock.
5. Leave **Count already shipped items** on **Off**. Then items that Shopify marks fulfilled are left out, so they are not packed twice. Turn it **On** only if you must pack them again. They are then packed and exported like the rest, and they lower the stock in inventory memory. Removing such a line gives the units back.
6. If a yellow box lists warnings, read them. If the file is the right one, click **Continue anyway**.

![The Setup tab with a new session and no files loaded](img/en/setup-empty.png)

![The Setup tab with the orders file loaded and the stock file still empty](img/en/setup-loaded.png)

> **Tip:** **Run analysis** stays grey until the orders file is loaded and its warnings are accepted. The **Run summary** card says why.

### 6. Run the analysis

1. Check the **Run summary** card on the right. It says how many orders and lines the run takes, which stock and which strategy.
2. Click **Run analysis**. You can also press **Ctrl+R**.
3. Wait. The Setup page shows the step the run is on. When the run finishes, the **Results** tab opens.

### 7. Check the results

Click **Results** in the sidebar. The table has one row for each order.

- **Ready** means the whole order can ship. **Blocked** means at least one SKU line is short, so the whole order waits. Excel files and Settings still say **Fulfillable** for Ready and **Not Fulfillable** for Blocked.
- The buttons **All**, **Ready** and **Blocked** show how many orders there are of each. Click one to see only those.
- To find an order, type an order number, customer or SKU in the search box.
- To narrow the list, click **Filters** and tick as many as you need under **Courier**, **Tags** or **Flags**. The number on the button shows how many are on. Tick **Starts with** to match only the beginning of a number, name or SKU. The flags are **Repeat**, **Unknown SKU**, **Low stock**, **3 or more lines**, **Partly shipped**, **Already shipped** and **Not checked**. **Clear all** turns the filters off. To keep the choice for later, click **Save as view**; find it again under **Views**.
- To choose and order the columns, click **Columns**. **Status** and **Order** always stay first.
- Click a row. The **Order detail** pane on the right says whether the order can ship and, if it cannot, why. An order short of stock shows one line for each missing SKU. The copy button beside the order number copies it.
- **Checks passed** at the end of the filter bar means the last run's self-check found nothing. A banner over the table means it did: open it to read what.
- To hold a ready order, click **Hold** in the detail pane. To mark a blocked order as ready, click **Mark ready**.
- Tick the boxes at the start of several rows to act on those orders together. Under the table you get **Tag**, **Export**, **Remove SKU…**, **Exclude** (take the orders out of this run) and **Clear**. **Undo** (Ctrl+Z) takes a change back.
- To make packing lists and stock exports, click **Export**. See section 8.
- To see what to ask the client for, click **Short SKUs** beside **Blocked**. It lists each SKU that keeps an order blocked, with **Ordered**, **In stock**, **Short**, **Orders blocked** and **Only this missing**. Click a row to see its orders, then **Show in orders** to open them in the table. **Copy list for client** copies every short SKU with its product and quantity, ready to paste into an email or a sheet. SKUs that are not in the stock file are not listed; a line above the list says how many orders they block. The search box works here; the order filters do not. The tab appears only when the session has stock numbers.

![The Results tab](img/en/results.png)

#### Items already shipped

- A line over the table, or beside **Checks passed**, says how many orders had items left out because the shop marks them fulfilled.
- A **!** mark means a line is **Partly shipped** or **Already shipped**. Open the order and read the yellow box. Check in the shop how many to send before you pack it.
- A partly shipped line goes on the packing list with its full quantity, and Packing Tool shows no mark for it.
- The Excel report lists these lines on the sheet **Already shipped**.

> **Note:** A repeat order is marked, but it is never held. It stays ready.

> **Note:** The verdict in the detail pane says who set the status. It reads either **Detected by the run, not set by a person.** or **Set by a person, not detected by the run.**

To add a product to an order:

1. Click the order, then click **+ Add product** in the detail pane.
2. Type the SKU or the product name, and click the product in the list.
3. Change **Quantity** if you need more than one.
4. Click **Add**. To take it back, click **Undo**.

### 8. Make the packing lists and stock exports

1. On the **Results** tab, click **Export**. The export panel opens on the right. Every packing list and stock export not made yet in this session is ticked; one already made is marked **Already made** and left unticked. **Out of date** means the orders changed after it was made, so make it again. Each shows how many orders it holds, with its filter under its name.
2. Untick what you don't need. The line under the packing lists says whether every ready order is on one of them. **Show** lists the orders that are on none.
3. If a stock export is ticked, under **Packaging** choose **Leave out** (no packaging materials), **Include** (in the stock export) or **Own file** (a file of their own).
4. Tick **Make barcode labels too** if you want one label PDF for each packing list.
5. Click **Export** with the number of files, for example **Export 2 files**. The panel lists what happened to each file. If one couldn't be written, close it in the other program and export again. Close the panel with **×**.

![The export panel beside the orders, with packing lists and a stock export ticked](img/en/export-panel.png)

The packing lists are saved in the session's `packing_lists` folder. Stock exports are saved in its `stock_exports` folder. Packing Tool reads the lists from `packing_lists`.

> **Note:** If the orders change after a packing list is made, make the list again. The new list replaces the old one.

### 9. Find an order

Press **Ctrl+K**, or click **Find an order in any session** in the middle of the top bar (on a narrow window, the search icon), and type the order number. The list under it shows every session of every client that has it, with Ready or Blocked and the tracking number. The chosen client comes first, then the newest. **Esc** clears and closes it.

The left end of the top bar shows the client and the open session. Click the session to open one of the client's newest five, **Browse all sessions** or **Open folder**. On Today and Reports it says **All clients**: picking a client there opens its sessions in Browse, and **New session** asks which client it is for.

![The Find an order box listing the sessions that have an order](img/en/find-order.png)

- A click opens that session with the cursor on the order. **Enter** does the same when the number matches exactly, or when you picked the row with the arrow keys. **Esc** closes the box.
- Type at least three characters to see numbers that only start like that.
- The first search reads every session, so it takes longer on a slow server. Results appear while it reads.

### 10. Work with the client's shop

#### The client's sites

Click the globe icon at the top right. The window shows the chosen client's sites, next to the app: each shop set up in **Shops…** by name (or Shopify while there is none), then PostOne and DPD. This window only shows the sites; the app reads a shop only for the counts below, and for one order when you press **Compare with the page**.

1. The first time, click **⋯** in the window, then **Addresses…**, and enter the client's site addresses. Every PC sees them.
2. Sign in on the site. Each client has its own sign-ins, saved on this PC only. They stay after the app is closed, until you sign out or the site ends them. Anyone using this Windows account can then open the site.
3. If a site refuses to sign in here, click **Normal browser**.
4. To remove this client's sign-ins from this PC, click **⋯**, then **Sign out…**.

#### Start a session from a downloaded export

1. In the sites window, download the orders export from the shop as usual. The file goes to the Downloads folder.
2. A strip in the window names the file and how many orders it holds. Click **New session** (or **Use in** with the session's name, when the open session has no orders file yet).
3. To check the shop against our sessions instead, click **Compare**. See section 13.

#### Open an order in the shop

This needs the shop to be set up in ⋯ → **Shops…**.

1. On **Results**, click the order, then click **Open in shop** (or right-click the row). The shop opens on that order, with our items and tracking numbers in a panel beside it.
2. If the client has several shops, choose the one the order is from. The app asks once for each orders file.
3. Compare, then click **Checked, next**. The arrows go to the previous and next order, and **Checked. Untick** takes the tick off. Results shows a tick by each checked order, and **Filters → Not checked** leaves the rest. If the order's items change later, the tick goes away.
   On a Shopify order, **Compare with the page** reads that one order from the shop and shows where the SKUs or units differ. It needs the sign-in from this window. It never ticks **Checked** for you.
4. Click a tracking number to open the courier's page. PostOne numbers that start with R have no page.

The order's own page opens when the orders file has the shop's **Id** column (**Order ID** for WooCommerce). Without it, the app opens the shop's search.

#### Shops: order counts on Today

Today can show how many orders each client's Shopify or WooCommerce shop has, such as those still to ship or those fulfilled this week. It reads the shop's own admin pages; it changes nothing there.

1. Choose the client, click ⋯, then **Shops…**.
2. Enter the shop's name, type and address. For Shopify it looks like admin.shopify.com/store/name.
3. Add one count or more and give each a name. For Shopify pick **Fulfilment**, **Payment**, **Ordered** (today, a number of days, this month or any date) and **Orders** (open only, archived or with archived). Choosing **Fulfilled** also takes in archived orders and, if there was no date, the last 7 days; change either if you like. For WooCommerce tick the order statuses.
4. Click **Test read**: each number appears beside its count. If it says a sign-in is needed, click **Open and sign in**, sign in with your password (a Proton Pass passkey doesn't work in the app; a password or a Windows passkey may), and test again. For WooCommerce, the first good test read lists the shop's own statuses.
5. Click **Save**.

The numbers then stand on the client's row on Today, under **In the shops**. Every PC sees the numbers, with the time and the PC that read them. The app asks a shop only when someone presses **Read now** or **Test read**, one shop at a time; opening Today reads nothing. **Read now** keeps a number younger than 5 minutes instead of asking again. Only a PC signed in to a shop can read it. For Shopify, a 0 from a count with a fulfilment choice but no payment or date filter is checked against other counts first. When every number is old, the time is said once at the top; otherwise the old number's shop says its own. A **Today only** or **This month** number read on an earlier day or month is not shown. When a read fails, the shop's line says why in red, never a number; pointing at the reason shows the last number read. If a sign-in is needed, click **Sign in** there.

### 11. Test session: try other stock numbers

Use it to check an orders file, or to see what more stock would free. Choose a client, click the arrow beside **New session**, then **Test session**.

1. Load the orders file. The stock file is optional.
2. In **Stock in test**, type the numbers to try. **Enough for all orders** raises every short SKU; **Back to the stock file** undoes what you typed.
3. Click **Run test**.

A yellow bar says a test is open. **Changed** lists the orders that became Ready or Blocked compared with the stock file. Change numbers beside the table and click **Run again**.

A test stays on this PC: nothing goes to history, stock memory, statistics or Packing Tool. Export, labels, order changes, tags and undo are off. **Close test** ends it; its numbers are not kept, and a test cannot be turned into a session. To do the work for real, load the files in a new session.

A SKU that is not in the stock file blocks its orders until you type a number for it.

### 12. Earlier sessions: Browse

1. Click **Browse** in the sidebar.
2. Click a tab to filter the sessions: **All**, **Active**, **Closed**, **Abandoned** or **Archived**.
3. To find a session by its name or comment, type in **Search sessions**.
4. Double-click the session to open it.

![The Browse tab listing four sessions of client ALMA](img/en/browse.png)

The **Status** column shows how far a session has come: **Loaded**, **Analysed**, **Packing**, **Packed**, **Shipped** and **Closed**.

- A session is **Shipped** when every packed order has a tracking number from the reference label tool.
- Only you close a session: tick it, click **Status** and choose **Closed**.
- **Paused** (a list was ended with orders unpacked), **Stale** (no packing for 7 days) and **Incomplete** (closed after packing started, before it finished) are listed under **Needs attention**.
- **Abandoned** and **Archived** sessions are set aside. Tick **Show archived** to see archived ones under **All**.
- An **Active** or **Closed** session with nothing new for 30 days is archived by itself.
- Tick two or more sessions and click **Export combined stock** to get one stock export for them all.
- **Comment…** adds a note that everyone who opens the client sees.

### 13. Reports

Click **Reports** in the sidebar (Ctrl+6). Choose the client, or **All clients**, and the dates: **This month**, **Last month**, **Last 30 days**, **Last 3 months** or your own dates.

| Tab | What it shows |
|---|---|
| **Sessions** | Each session with its orders, packed count and missing tracking. Click a row to open it. |
| **To check** | Orders that are **Not packed** or have **No tracking**. |
| **Compare with shop** | Where the shop and our sessions don't agree. |
| **Clients** | Orders and items per client, compared with the period before. |
| **Products** | Units sold by SKU. |
| **Busy days** | Orders per week and per weekday. |
| **Packing** | Packing speed by client, session or packer. |

**Export to CSV** saves the table. If the file isn't saved, close it in Excel and try again.

![The Reports screen listing sessions](img/en/reports.png)

#### Compare with the shop

Open the **Compare with shop** tab, choose the client, then give it the shop's orders export: **Choose file…**, drop it on the page, or **Compare** on a download in Client sites. Best: all orders from the last 30 days. If the file has no order status, answer whether all its orders are still open.

The orders that don't agree are in five lists: **Missed**, **Cancelled**, **Changed**, **Packed, still open** and **Sent, not packed**. The line under the table counts the rest.

- In **Missed**, the orders are ticked for you, except ones already Ready, loaded or excluded. Check the ticks and click **New session with … orders**. An order that is already Ready in a session can't be ticked: pack it from that session.
- If the client's shop marks orders fulfilled before they are packed, tick **Fulfilled orders may not be sent yet**.
- A click on a row opens the order in its session; the arrow opens it in the shop.

### 14. Tools: courier labels and barcodes

Click **Tools** in the sidebar. The tools need an open session. They read the session's files and save into its folder.

![The Tools tab with the Reference labels card on the left and the Barcode labels card on the right](img/en/tools.png)

To stamp the reference number on each courier label:

1. Under **Labels from**, choose **PostOne** or **Speedy, DHL, FedEx**.
2. Click **Choose PDF…** next to **Labels PDF** and pick the courier labels file.
3. With **PostOne** only: click **Choose CSV…** next to **Mapping CSV** and pick the PostOne export with the tracking and reference numbers. **Speedy, DHL, FedEx** needs no CSV.
4. Check **Output folder**. To save somewhere else, click **Change…**.
5. Choose **Driver** or **Raw ZPL** under **Print mode**, then pick the printer. The choice is saved on this PC.
6. Click **Process labels**. When the labels are ready, click **Print…** (with **Raw ZPL** the button is **Print** and sends straight to the printer).

To make barcode labels for a packing list:

1. Choose the list under **Packing list**. If the list is missing, click **Refresh**.
2. Tick **Add QR labels (order number)** if you need QR codes.
3. Click **Generate barcode labels**. Each list gets its own folder, which **Output folder** shows.

### 15. Logs

Click **Logs** in the sidebar. The log lists what the app did and any problems it found.

1. Pick **All**, **Activity** or **Execution** to choose the source.
2. Pick **Info**, **Warning** or **Error** to choose the level. The numbers show how many entries each level has.
3. To find a message, type in **Search messages and sources**.
4. To see the details of an error, click ▸ on the **Error** row.
5. Tick **Follow the newest entry** to keep the latest line in view. Tick **Wrap long messages** to read long lines.
6. To keep a copy, click **Save as text**. It saves the entries shown now, so choose **All** first if you need everything.

![The Logs tab with the Info entries from a new session and the Follow the newest entry box ticked](img/en/logs.png)

### 16. When something goes wrong

Each message below is the text the app shows.

#### This PC can't reach the fulfilment server

The Setup page says **This PC can't reach the fulfilment server**. The sidebar says **Server unreachable**. Your loaded files stay loaded.

1. Click **Retry** in the sidebar.
2. If it still fails, click **Server connection…** and check the server path. If you change it, click **Save** and restart the app.
3. If it still fails, ask the person who looks after the server.

#### Another PC changed this session

The app shows **Another PC changed this session**. Someone on another PC saved the session after you opened it. The app refuses to save your change or to export. Reopen the session to load their changes.

1. Click **Browse**, then double-click the session to open it again.
2. Make your change or export again.

#### A SKU isn't in the stock file

When you add a product, the list can offer a SKU marked **Not in the stock file**. Adding it shows **SKU-123 isn't in the stock file. Press Add anyway to add it.** SKU-123 stands for the SKU you typed.

1. Check the SKU for typing mistakes.
2. If the SKU is right, click **Add anyway**.

#### The orders file couldn't be read

Excel often saves CSV files in the wrong encoding. Save the file as **CSV UTF-8**, then click **Replace**.

#### A column is missing

The card says **No … column**, for example **No SKU column**. Check that you loaded the right file. If the shop's export changed its column names, click the button that opens **Orders mapping** or **Stock mapping**.

#### A file couldn't be written

The message says **Couldn't write** and the file name. Close the file in Excel, check the server connection, then export again.

#### The app doesn't start: Cannot Connect to Server

1. Check this PC's network.
2. Click **Retry**.
3. If it still fails, ask the person who looks after the server for the right path. Type it in, click **Test Connection**, then click **Retry**.

---

## Part 2 — Setting up

### Create a client

1. Open the client menu and click **New client…**.
2. In **Name**, type the client's name. The **ID** is suggested from it. Change it if you need to: letters, numbers and underscores only, up to 20, and it can't be changed later.
3. In **Copy settings from**, choose **Defaults** or another client.
4. Choose a **Group** and a **Colour** if you need them. Tick **Pin to the top of the client list** to list the client first.
5. Click **Create client**. The new client starts with the default Shopify settings. You can change them later on the **Profile** page.

![The New client window with fields for name, ID, group, settings to copy, colour and pin](img/en/client-new.png)

### Archive, restore or delete a client

1. To hide a client, open its **Profile** page in **Client settings** and click **Archive client…**. The client is hidden in Fulfilment and in Packing Tool. Its sessions are kept.
2. To show an archived client again, open the client menu, click **Manage clients…** and open **Archived**. Click **Restore** beside the client.
3. **Delete client…** removes the client and its folders for good. A client that has sessions can only be archived.

![The Manage clients window on Archived, listing HERBAR with its archive date and a Restore button](img/en/client-archived.png)

### Groups and pins

1. To make, rename or remove a group, open the client menu and click **Manage clients…**. Type a name under **Groups** and click **Add**. Use the pencil to rename, the bin to delete, and the coloured dot to change the colour.
2. To put a client in a group, open its **Profile** page and choose the **Group**.
3. A pinned client is listed first, under **Pinned**, in the client menu.

### Client settings

Click **Client settings** at the bottom of the sidebar. Choose a page on the left. Click **Save** to keep your changes. Click **Cancel** to close the window. If you have unsaved changes, the app asks: **Keep editing**, **Discard** or **Save & close**.

### Profile

![The Profile page with the client name, group, colour, pinned switch and statistics](img/en/settings-profile.png)

- Change the **Name** and the **Group**. Turn on **Pinned** to pin the client to the top of the client menu.
- **Statistics** is read only. It shows **Sessions**, **Last session** and **Last accessed**.
- The page also has **Archive client…** and **Delete client…**. See section "Archive, restore or delete a client".

### General

![The General page with the CSV delimiters set to Auto and the low-stock threshold set to 5](img/en/settings-general.png)

- For **Stock CSV delimiter** and **Orders CSV delimiter**, keep **Auto**. The app finds the separator in each file. Choose **Comma**, **Semicolon**, **Tab** or **Other** only if Auto gets it wrong.
- **Low-stock threshold** sets when a SKU counts as low. A SKU is low when fewer than this many are left after the orders are allocated. Results marks it **Low stock**.

### Orders mapping

![The Orders mapping page listing the CSV column for each order field, with the required fields marked](img/en/settings-mappings.png)

- This page says which column of the orders file holds each field.
- Click **Read columns from CSV…** and pick a sample orders file. The lists fill with its columns.
- Pick the column for each field. The fields marked **Required** must be set: **Order number**, **SKU**, **Quantity** and **Shipping method**.

### Stock mapping

The stock mapping page works like **Orders mapping**, for the warehouse stock file. Click **Read columns from CSV…** and pick the column for each field.

- **SKU** and **Quantity** are required.
- **Expiry date** is optional. When it is set, stock is used oldest expiry first, and each packing list row shows its lot. The app reads the dates as YYMMDD, YYYYMMDD, DDMMYY or MMYY.
- **Batch** is optional. It keeps separate deliveries of one SKU apart, and each packing list shows it.

### Rules

![The Rules page with six rules and their When and Then lines](img/en/settings-rules.png)

- Rules change orders at the end of each analysis. They run from top to bottom.
- Click **Add rule** to make a rule. Each rule has a **When** part and a **Then** part.
- Use the switch on a rule to turn it on or off. Use the arrows to move it up or down.
- Click **Test…** to try a rule on the last analysis. It works only after an analysis has run, and only for a rule with at least one condition.

### Sets

![The Sets page with one set, 01-BODY-1010, that contains 01-FACE-1010 once](img/en/settings-sets.png)

- A set SKU on an order is replaced by its components before stock is allocated.
- Click **Add set** to make a set. Use **Import** or **Export** to move sets in and out.
- To find a set, type in **Filter by SKU or component**.

### Weight

![The Weight page with the volumetric divisor, the products list and the boxes list](img/en/settings-weight.png)

- **Divisor** sets the volumetric weight. The volumetric weight is length × width × height ÷ divisor. Use 6000 for DPD and Speedy. Use 5000 for DHL and FedEx.
- **Products** lists the size of each SKU in cm. A SKU with no packaging ships as it is and needs no box. Click **Add product**, or use **Import** to load a CSV.
- **Boxes** lists the boxes that orders are packed in. The analysis picks the smallest box an order fits. Click **Add box**, or use **Import…** to load a CSV.

### Reports

![The Reports page listing one packing list and one stock export, each with its filter and match count](img/en/settings-reports.png)

- This page lists the packing lists and stock exports that the client makes from **Results**. See section 8.
- Click **Add packing list** or **Add stock export** to add a report.
- Each report has a filter. Only the orders that match it go into the report.

### Tag categories

![The Tag categories page with seven categories, each with its tags](img/en/settings-tags.png)

- An order can carry internal tags. Tags are grouped in categories, and each tag belongs to one category.
- Click **Add category** to make a new category.
- The category with the **Write-off** badge is the packaging category. Its tags are the packaging an order uses up; see **Packaging** in section 8.

Getting help: click ⋯ and then **User guide**, or press **F1**, to open this guide.
