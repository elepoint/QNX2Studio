/*
 * control.c - YOUR control rule for the Conv1 conveyor.
 *
 * Decide the target belt speed (percent of maximum) from the number of items
 * waiting in front of the conveyor. main.c reads the queue depth (0..20),
 * calls this function once, and publishes the returned value.
 *
 * Goal for the first run:
 *   - 0 items      -> stop (0%)
 *   - 1..4 items   -> 30%
 *   - 5 or more    -> 70%
 *
 * Steps:
 *   1. Replace the body of choose_speed_pct() with your rule.
 *   2. Delete the QNX2STUDIO_STARTER_TODO line below.
 *   3. Save, then press "Build & Deploy".
 */

#define QNX2STUDIO_STARTER_TODO 1

unsigned choose_speed_pct(unsigned queue_depth)
{
    (void)queue_depth;
    return 0u; /* TODO: write your rule here */
}
