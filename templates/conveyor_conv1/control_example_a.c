/*
 * Reference answer for the first run ("version A").
 * Empty queue stops the belt, 1..4 items run at 30%, 5 or more run at 70%.
 */

unsigned choose_speed_pct(unsigned queue_depth)
{
    const unsigned boost_at = 5u;
    if (queue_depth == 0u) {
        return 0u;
    }
    return queue_depth >= boost_at ? 70u : 30u;
}
