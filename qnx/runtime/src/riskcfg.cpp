// riskcfg: prints the risk engine's default configuration as JSON, straight from default_risk_config().
// The workbench reads this so its scene uses the same decel / reaction time / margin as the runtime,
// instead of keeping a second copy of the constants. Read-only; changes nothing.
#include <stdio.h>

#include "risk_types.h"

int main() {
    const edgert::RiskConfig c = edgert::default_risk_config();
    printf("{\"decel_mm_s2\":%u,\"reaction_time_ms\":%u,\"margin_mm\":%u,\"t_warn_ms\":%u,\"t_crit_ms\":%u,"
           "\"v_max_mm_s\":%u,\"v_restricted_mm_s\":%u,\"v_crawl_mm_s\":%u,\"v_invalid_mm_s\":%u,"
           "\"max_sensor_age_ms\":%u,\"min_confidence_u8\":%u}\n",
           (unsigned)c.decel_mm_s2, (unsigned)c.reaction_time_ms, (unsigned)c.margin_mm, (unsigned)c.t_warn_ms,
           (unsigned)c.t_crit_ms, (unsigned)c.v_max_mm_s, (unsigned)c.v_restricted_mm_s, (unsigned)c.v_crawl_mm_s,
           (unsigned)c.v_invalid_mm_s, (unsigned)c.max_sensor_age_ms, (unsigned)c.min_confidence_u8);
    return 0;
}
