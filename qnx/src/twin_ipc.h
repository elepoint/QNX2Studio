#ifndef TWIN_IPC_H
#define TWIN_IPC_H

#include <stdint.h>
#include <sys/neutrino.h>

#define TWIN_SAFETY_NAME   "twin_safety"
#define PULSE_TICK_CODE    (_PULSE_CODE_MINAVAIL + 1)
#define PULSE_ESTOP_CODE   (_PULSE_CODE_MINAVAIL + 2)

/* Custom msg_type values (used when hdr.type == 0x0000, strictly below _IO_BASE 0x0100) */
enum twin_msg_type {
    MSG_GET_STATS       = 1,
    MSG_BREACH          = 2,
    MSG_RESET           = 3,
    MSG_ACTUATE         = 4,
    MSG_NOTIFY_RECOVERY = 5,
    MSG_TEST_BLOCKED    = 6
};

enum twin_safety_state {
    SAFETY_RUN  = 0,
    SAFETY_TRIP = 1
};

typedef struct {
    struct _pulse hdr;        /* hdr.type MUST be set to 0x0000 by MsgSend callers */
    uint32_t      msg_type;   /* enum twin_msg_type */
    char          path[192];  /* device branch path, e.g. "/dev/twin/Plant/Workcell01/CB1" */
    char          value[32];  /* requested state: "RUN" or "STOP" */
    double        recovery_ms;/* populated on MSG_NOTIFY_RECOVERY */
} twin_req_t;

typedef struct {
    int32_t  ok;              /* 1 = accepted/ok, 0 = rejected/error */
    int32_t  safety_state;    /* SAFETY_RUN (0) or SAFETY_TRIP (1) */
    uint32_t recovery_count;
    double   last_recovery_ms;
    double   min_us;
    double   avg_us;
    double   p99_us;
    double   max_us;
    char     reason[64];      /* "OK", "TRIP_LATCHED", "INVALID_ARG" */
} twin_reply_t;

#endif
