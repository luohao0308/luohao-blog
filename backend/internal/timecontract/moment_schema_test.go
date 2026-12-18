package timecontract

import "testing"

func TestSupportedUTCSchema(t *testing.T) {
	for _, v := range []uint64{0, 20, 21, 22, 23, 24, 999} {
		if supportsUTC(v) != (v == 21 || v == 22 || v == 23) {
			t.Errorf("schema %d", v)
		}
	}
}
