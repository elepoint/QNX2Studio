# QNX SDP 8.0 x86_64 build. Load the SDP environment first (qnxsdp-env.bat / qnxsdp-env.sh).
QCC     ?= qcc
TARGET  ?= -Vgcc_ntox86_64
CFLAGS  := $(TARGET) -Wall -Wextra -O2
BUILDDIR := build

BINS := $(BUILDDIR)/safety_ctrl $(BUILDDIR)/supervisor $(BUILDDIR)/qpp_adaptor \
        $(BUILDDIR)/load_gen $(BUILDDIR)/lab_input

.PHONY: all clean

all: $(BINS)

$(BUILDDIR)/supervisor $(BUILDDIR)/safety_ctrl: LDLIBS := -lslog2
$(BUILDDIR)/qpp_adaptor: LDLIBS := -lsocket -ljson -lslog2
$(BUILDDIR)/supervisor $(BUILDDIR)/safety_ctrl $(BUILDDIR)/qpp_adaptor: src/twin_ipc.h

$(BUILDDIR)/%: src/%.c | $(BUILDDIR)
	$(QCC) $(CFLAGS) $< $(LDLIBS) -o $@

ifeq ($(OS),Windows_NT)
SHELL := cmd.exe
.SHELLFLAGS := /d /c

$(BUILDDIR):
	@powershell.exe -NoProfile -Command "[void](New-Item -ItemType Directory -Path '$(BUILDDIR)' -Force -ErrorAction Stop)"

clean:
	@powershell.exe -NoProfile -Command "if (Test-Path -LiteralPath '$(BUILDDIR)') { Remove-Item -LiteralPath '$(BUILDDIR)' -Recurse -Force -ErrorAction Stop }"
else
$(BUILDDIR):
	@mkdir -p $(BUILDDIR)

clean:
	rm -rf $(BUILDDIR)
endif
