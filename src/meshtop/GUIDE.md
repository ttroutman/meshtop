# MeshTop operator guide

MeshTop was written for the BQ Voyage Station G3 with a Radxa Cubie A7Z
board. Live radio monitoring uses openHop Repeater running on Linux.
MeshTop reads the station's existing telemetry. It cannot connect
directly to a standalone microcontroller repeater.

## Try it offline

    meshtop --demo --view reach

Look for DEMO at the top. Choose a channel and press Enter to see its
senders. Press Enter on a name to see their saved posts, then again on a
post to inspect the relay evidence. Esc retraces your steps. Press q to
quit. The demo runs on Linux or macOS without openHop, a radio or a
network connection.

## Open a live station

Run MeshTop on the Linux station to see its board metrics. From another
computer, replace operator@station with your SSH login and host.

    ssh -t operator@station '~/.local/bin/meshtop'

MeshTop reads ~/.config/meshtop/config.toml and falls back to the older
~/.config/mesh-tui/config.toml. Use --config to choose a different file.
Check the LIVE label and your station name. Closing the viewer leaves
radio forwarding and the GUI running.

    meshtop --check
    meshtop --view packets --window 900
    meshtop --view senders
    meshtop --view reach
    meshtop --guide | less

The eight --view names are top, packets, neighbors, channels, contacts,
g3, senders and reach. Use --no-color for a monochrome terminal.

## A quick station check

1. Start on 1. Read the source warnings at the bottom, then compare RX,
   Fwd, queue depth, airtime and host temperature. Allow about five
   seconds for the first rates. A pair of dashes (--) means unavailable.
2. If RX is busy but conversations seem quiet, open 4. Compare GUI RX
   with the age of the last allowed post. Open 6 for source details.
3. Press 7, then p for the highest incoming hop counts or a for the
   latest senders. Open 8 to compare channels and station reach.

## Move around

- Press 1 through 8 to jump to a screen, or Tab to cycle through them.
- Up and Down or k and j select a row. Page Up and Page Down move farther.
  End selects the last row. Selection follows that record as the list
  changes. Home or f returns to following the first row.
- Enter opens a group or record. Press ? for keys or h for this guide.
  Use j and k to scroll. Esc closes the current detail or help screen.
- Space freezes the display, including the clock. Collection continues.
  Press Space again to resume.
- Press s to advance the sort column and r to reverse it. A header ending
  in v sorts descending, ^ ascending. Missing values go last.
- Press / and type part of a name, message or metric. Matches ignore case.
  Enter applies the filter. Esc clears it. Station metrics and window
  totals keep their original scope. Esc from a group restores the parent
  selection, sort and filter. Switching screens resets sorting and filters.

## 1 Top and 2 Packets — investigate a burst

1. Top initially ranks packet types and routes by receptions. Press w
   to cycle through 10 seconds, 1 minute and 15 minutes. This window
   applies to Top and Packets only.
2. With at least 20 rows and some traffic, read the three strips left
   to right. They share the RX peak and time scale. A dot indicates no
   recorded event in that cell. Missing history can look quiet. The
   strips include all groups even when filtering.
3. Press g to group by last hop. Press g again for route, then again
   for type. Choose a busy group and press Enter for its receptions.
   Open a packet to inspect its time, signal, flags and available path.
4. Esc closes the detail. Clear any filter with Esc, then Esc returns
   from the group to Top. Press 2 directly to see all receptions.

RX includes repeated copies. Dup counts rows marked duplicate. Fwd
counts rows openHop marked transmitted. Delivery remains unknown.
Counts use available flags only.

Top shows median received power in dBm and signal-to-noise ratio in dB.
Packets shows individual readings. They describe the final hop into
your station. Zero SNR is hidden because some feeds use zero for an
absent reading.

### Are Wi-Fi and MQTT working?

- Wi-Fi shows the local interface, network name and signal when available.
  UP means association or carrier is present. DOWN means disconnected.
  WEAK marks a signal at or below -75 dBm. ERRORS or DROPS means the
  corresponding interface counter increased in the last interval.
  All processes on the interface contribute to these counts.
- The two MQTT rows show the supported broker targets. With observer
  checks enabled, MeshTop checks each analyzer every minute. The pkt age
  refers to the last packet it received. The /h count covers the last
  hour. The two feeds may overlap. Never add their counts together.
- FRESH means a packet arrived within two minutes. QUIET means an observer
  update or packet arrived within ten minutes but no packet in the last
  two. STALE means both timestamps are older. UNKNOWN means a check
  failed or the poll is too old. WAIT means a check is pending. OFF
  means external checks are disabled. These labels describe receipts.
  They cannot prove an active MQTT session.
- When available, local shows messages accepted by the local MQTT client
  in the last ten completed minutes, including possible status messages.
  Open 6 and search for /mqtt or /wifi for individual readings.

If one feed is STALE and the other FRESH, check the lagging analyzer and
broker first. If both are QUIET, check the latest packet time on 2.
If both checks fail, look for DOWN, WEAK or rising Wi-Fi error counts.

### Who might have sent the last hop?

Read a flood path toward its final entry. For example, A1B2 / 2B Ridge?
means a two-byte prefix matches one known repeater candidate. The
inventory holds up to 512 nodes. Unseen nodes can share that prefix.

- A1 / 1B ambiguous means several known nodes match. Press Enter on a
  packet for up to five possible repeaters and short IDs per ambiguous
  hop. A bare prefix and width give no candidate name.
- Search for /ridge to find a labeled last hop. The group follows the
  prefix and byte width even if the name changes.
- Zero-hop indicates evidence of no prior relay. Unknown means insufficient
  path information. Directed routes and trace data cannot identify the
  previous transmitter this way.

## 3 Neighbors and 5 Contacts — check a station

Press 3 for advertised repeaters or 5 for companions and other roles.
Search by name or short ID. Press Enter to check the evidence, last seen
time and stored signal. A tilde suffix distinguishes colliding short IDs.

Press g to show only nodes with zero-hop history. Press g again for all.
The direct observation and stored signal can predate the latest advert,
which may have arrived through relays. Neither screen establishes a login
or active connection.

## 4 Channels — catch up on messages

Channel reading is optional. It uses the MeshCore GUI archive for a
compatible G3 companion. List the exact feeds you want in your profile,
for example `channels = ["Public", "#example"]`, then reopen MeshTop.
An empty list disables reading. Public and #public are separate.

Press c to cycle through allowed feeds and the combined transcript.
Search for a sender or phrase. Press Enter for the saved line, local
date, relay evidence and signal. A trailing ~ on a channel or sender
marks a shortened label.

The reader keeps up to 250 recent inbound posts across the selected
channels. It excludes direct messages. The GUI has already decoded these
posts. A public channel can still use encryption on the air. MeshTop
does no decryption and never takes over the serial port.

### How reliable is the hop count?

Hops counts incoming relays on the saved copy. In detail, reported
means the GUI saved a positive count alone. Path means a sequence of
short prefixes was available. A ? marks a local repeater candidate.
Missing or conflicting evidence, invalid metadata and a zero without
a path show --. A default zero cannot establish direct reception.

### Is the channel reader keeping up?

GUI RX measures time since the GUI wrote its receive log. File measures
the last write to the whole message archive. Last allowed measures the
newest incoming post on any configured channel. The GUI can buffer
writes. A recent RX log with old posts can mean quiet channels.

If a packet arrived in the last two minutes but the GUI RX log has been
idle for at least five minutes, the footer warns and --check returns a
failure. Open 6 and try /gui and /service. A running GUI can lose its
serial connection after a bridge restart. The warning requires a readable
log timestamp and recent packet evidence.

## 6 G3 — check load and forwarding

Press 6, type /cpu and press Enter. Compare CPU use, temperature and
frequency. Try /service, /queue and /airtime separately. Available metrics
depend on the radio feed and the computer running MeshTop. The RAM number
is available MiB. The RAM bar shows the used fraction.

Station/min scales the latest counter changes to a minute. It can spike
after a short burst. Changing w leaves this rate unchanged. Interval
airtime estimates the share of time transmitting or receiving. Forward
latency is a local mean in milliseconds. Q is current router queue depth.
Drop counts station drops. CRC appears only when supplied.

## 7 Senders — who is talking?

Each row groups one claimed name on one channel. People may share names
or use several names. The ranking excludes unnamed posts. Use 5 for
advertised companion roles. Names cannot reliably identify devices.

- Press m for most posts, p for maximum hops or a for newest activity.
  At wider widths bars compare message counts with the largest visible row.
- Press w to cycle through 6 hours (default), 24 hours, all saved posts,
  15 minutes and 1 hour. This setting is shared with the channel table
  on 8. Capped warns that the 250-post limit across all allowed feeds
  could omit older traffic in the chosen span.
- Use c to cycle feeds on 7 or 4. If you arrived through Enter, Esc
  returns to the parent list. Press 7 or 4 directly to leave that selection.
- Msgs counts saved posts. Known (#H on small screens) counts posts with
  usable hop evidence. Med and Max summarize those counts. Compare
  sample sizes before interpreting an outlier.
- The heading counts posts with paths. Paths (Pth) counts distinct
  prefix sequences in that row. Several posts can share one path.
  A -- means there were no usable sequences.
- Age is time since the latest post. Last (Now) and SNR describe that
  post's hop count and arriving signal-to-noise ratio in dB.

## 8 Reach — where is there evidence of reception?

The upper panel covers 24 hours. Each analyzer has its own row. Direct
observers counts other stations the analyzer lists as hearing yours
directly. Farthest is the greatest reported distance among those with
usable positions. Two-way est. counts peers with inferred traffic in
both directions. The sets can differ and analyzer results can overlap.

The lower table summarizes incoming posts per channel, including unnamed
posts. Names counts distinct nonempty names. The hop columns work as on 7.
Press Enter to see the named senders. Follow a name into 4 to inspect
individual posts within the same time span.

Longer paths can reflect routing choices or repeated hops. These readings
cannot establish a coverage radius, how many people read a post or whether
a particular forwarded message reached a destination.

The optional mqtt_observer_id enables both delivery and reach checks.
MeshTop requests station reach every ten minutes from the two supported
public analyzers using the station's public observer ID. It sends no
message hashes, names, paths or channel text. Failed or stale reach
checks hide the estimates. Local activity works with these checks off.

## When readings look wrong

- **Blank rates** — Wait for two successful polls after startup or a reset.
  A single --snapshot cannot measure live deltas. Snapshots can include
  names, network details and message text. Review them before sharing.
- **Stale values** — Resume if frozen. Press 6 and search for /sources.
  Footer ages measure time since successful polls. Row ages measure
  time since observations. Screen 6 can retain older values.
- **Missing radio data** — Run meshtop --check to inspect enabled readers
  without message text. Check permissions and the configured endpoint.
  On G3 systems with the optional pilot endpoint, HTTP 401 can appear
  during startup. Check /boot on 6 and try again once startup completes.
- **Incomplete history** — MeshTop keeps up to 2,000 receptions for
  15 minutes. After startup, archive polls cover up to 512 new record IDs
  each. Gaps or a partial stats feed can lower counts.
- **Clipped text** — Use Enter for details or enlarge the terminal. Allow
  at least 66 columns by 15 rows. Try 100 by 24 for charts and names.
