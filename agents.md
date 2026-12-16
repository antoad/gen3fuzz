
Gen3fuzz is a project that uses the open source Pokemon Showdown battle simulator alongside a real emulation of Pokemon Firered (generation 3) to test the accuracy of mechanics of the battle simulator. The goal is to find edge cases and situations that very rarely come up in real pokemon battles (weird combinations of moves, statuses, and ability interactions) to see if any innaccuracies exist in the battle simulator.

This document is not complete and may be modified or amended if it is beneficial.

# General Overview

This overview is a _plan_ of future implementation. It may depend on features in the _working_ section to be completed in order to work correctly.

The general strategy of running this program at a high level looks like this:

* Decide an "interesting" test case using one of several strategies. This test case is a "battle state" that should include current pokemon statuses of both sides, together with a "battle action" that includes the choices of both sides such as move choices or switching.
  - Ideally, the "interesting" test case should be one where many things are supposed to happen, by some metric.
* Construct the test case in the simulator to determine what _should_ happen. This result is a range of outcomes (most commonly, a damage range, but also potentially a list of things that might happen given paralysis, move accuracy, etc.)
  - This range of outcomes is a set of disjoint "outcome"s that each consist of "battle state"s
* Load a "golden savestate" in the emulator, which is a set battle savestate.
* Convert the test case starting "battle state" into the byte values that should go into each location in memory in the "golden savestate"
* Load the emulator at the golden savestate, modify the values in memory according to this test case, and run the emulator until a predicate "turn over" is true of memory in the emulator.
* Repeat this last step a configurable number of times, collecting the data values in memory that correspond to the ending "battle state".
* Convert these memory values into "battle state"s.
* Check the consistency of these "battle state"s against the earlier simulated outcomes, checking statistics on them (do they fall into the appropriate buckets the appropriate number of times)

# Architecture

This architecture is not necessarily realized yet. See the _working_ section for more information.

The bulk of the code here is written in Python. The python code reaches into any C code necessary in mGBA via FFI, to avoid (to the extent is possible) any modifications of the C code. For more information, see the _dependencies_ section.

## Dependencies

These forks have not necessarily been completed. See the _working_ section for more information.

A local fork of the open source emulator mgba is maintained here. Changes will be made to facilitate discovery of memory locations of important variables such as Pokemon species, status, and HP values, to the extent that memory location discovery may not already exist. This fork will have a python interface exposed.

A local fork of the smogon damage calculator with a python interface exposed is kept here.

# Working

This has two sections, _planned_ and _completed_ which describe the necessary steps needed to complete the project, or ones that have been completed respectively.

As you the agent complete tasks in the _planned_ section, you can write details about what has been done in the _completed_ section

## Planned

This section is not a complete list of tasks, only including immediate tasks that are of the higher relative priority.



## Completed

Nothing is here yet.