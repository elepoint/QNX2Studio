# Reference build for the Conv1 lab app. The workbench runs the same commands
# with a fixed argument array, so this file is for manual use only.
#   make qnx   -> QNX 8.0 x86_64 (needs the QNX SDP environment loaded)
#   make mock  -> host gcc build that reads/writes plain files (MOCK_QNX)

SRC := src/main.c src/control.c

qnx:
	qcc -Vgcc_ntox86_64 -Wall -Wextra -O2 $(SRC) -o build/conv1_app

mock:
	gcc -DQNX2STUDIO_MOCK_IO -Wall -Wextra -O2 $(SRC) -o build/conv1_app_mock

.PHONY: qnx mock
