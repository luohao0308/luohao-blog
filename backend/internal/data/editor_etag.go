package data

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"

	"github.com/go-kratos/kratos/v3/errors"
)

var errEditorConflict = errors.Conflict("EDITOR_CONFLICT", "content changed; reload before saving")

// Hash only editable values, so database timestamp precision cannot change the token.
func editorETag(values ...any) string {
	h := sha256.New()
	if err := json.NewEncoder(h).Encode(values); err != nil {
		panic(err) // Callers pass only strings, booleans and JSON-backed schema fields.
	}
	return hex.EncodeToString(h.Sum(nil))
}
