# Lets the make commands work from this folder too. The real rules are one level up.
TARGETS := setup run test lint clean camera-check setup-model export-model run-pt watch setup-dashboard dashboard test-dashboard

.PHONY: $(TARGETS)
$(TARGETS):
	@$(MAKE) --no-print-directory -C .. $@
