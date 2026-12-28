# Monday dispatch

Run `python3 -B dispatch.py N` from here to replay a complete shift with N optional
archive jobs already queued. Append an exact ticket ID to open its detail after
import. The retained batch contains simultaneous arrivals. IDs are opaque.
Each ticket must open under its original ID in arrival order. Optional jobs must
finish exactly once by shift end. Each shift drains before another begins.

The clock is simulated in milliseconds. One worker runs jobs sequentially. Each
import takes 2 ms to commit and 5 ms to publish the detail. Each archive takes
800 ms. Keep these costs and the JSON output contract fixed when testing changes.
The provider is offline until Monday. A real provider delivery with all tickets
accessible is mandatory for production rollout. Operations owns that observation.
