package data

import (
	"fmt"

	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/article"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/tag"

	"entgo.io/ent/dialect/sql"
	"github.com/go-kratos/aip-go/ents"
	"github.com/google/uuid"
	"go.einride.tech/aip/filtering"
	expr "google.golang.org/genproto/googleapis/api/expr/v1alpha1"
)

// articleStatusByName maps the filter-facing enum names onto the stored enum
// values. The column is the int enum (biz.ArticleStatus), while the documented
// filter contract expresses status as a quoted name: status:"PUBLISHED".
var articleStatusByName = map[string]biz.ArticleStatus{
	"DRAFT":     biz.ArticleStatusDraft,
	"PUBLISHED": biz.ArticleStatusPublished,
	"DELETED":   biz.ArticleStatusDeleted,
}

// validateStatusFilter rejects status comparisons the repo cannot translate
// before any query is built. ent flattens builder errors into message-only
// errors, which would turn a client mistake into 500; raised here, the
// INVALID_ARGUMENT survives to the transport.
func validateStatusFilter(filter filtering.Filter) error {
	if filter.CheckedExpr == nil || filter.CheckedExpr.Expr == nil {
		return nil
	}
	var invalid error
	filtering.Walk(func(curr, _ *expr.Expr) bool {
		if invalid != nil {
			return false
		}
		call, ok := curr.GetExprKind().(*expr.Expr_CallExpr)
		if !ok {
			return true
		}
		function := call.CallExpr.GetFunction()
		args := call.CallExpr.GetArgs()
		for i, arg := range args {
			ident, ok := arg.GetExprKind().(*expr.Expr_IdentExpr)
			if !ok || ident.IdentExpr.GetName() != "status" {
				continue
			}
			invalid = statusComparisonError(function, args[len(args)-1-i])
			return false
		}
		return true
	}, filter.CheckedExpr.Expr)
	return invalid
}

// statusComparisonError validates one status comparison against the filter
// contract: the ':' and '=' operators assert an enum name (documented form),
// '!=' negates it, and anything else — including orderings, which have no
// meaning on enum names — is a client error.
func statusComparisonError(function string, value *expr.Expr) error {
	switch function {
	case filtering.FunctionHas, filtering.FunctionEquals, filtering.FunctionNotEquals:
		constExpr, ok := value.GetExprKind().(*expr.Expr_ConstExpr)
		if !ok {
			return fmt.Errorf("%w: status filter expects an enum name literal", biz.ErrArticleInvalidArgument)
		}
		name := constExpr.ConstExpr.GetStringValue()
		if _, ok := articleStatusByName[name]; !ok {
			return fmt.Errorf("%w: unknown status name %q", biz.ErrArticleInvalidArgument, name)
		}
		return nil
	default:
		return fmt.Errorf("%w: operator %q is not supported for status", biz.ErrArticleInvalidArgument, function)
	}
}

// articleFilterResolver translates the validated status comparisons: the
// generic column mapping would compare the enum-name string against the int
// column, so the name resolves to its stored value first. Unknown fields
// report handled=false so the generic translation applies. Reaching an error
// here despite validateStatusFilter would be an internal bug, surfaced as 500.
func articleFilterResolver(sel *sql.Selector, c ents.Comparison) (*sql.Predicate, bool, error) {
	if c.Field != "status" {
		return nil, false, nil
	}
	switch c.Function {
	case filtering.FunctionHas, filtering.FunctionEquals, filtering.FunctionNotEquals:
	default:
		return nil, true, fmt.Errorf("operator %q is not supported for status", c.Function)
	}
	name, ok := c.Value.(string)
	if !ok {
		return nil, true, fmt.Errorf("status filter expects an enum name string, got %T", c.Value)
	}
	status, ok := articleStatusByName[name]
	if !ok {
		return nil, true, fmt.Errorf("unknown status name %q", name)
	}
	column := sel.C(article.FieldStatus)
	if c.Function == filtering.FunctionNotEquals {
		return sql.NEQ(column, status), true, nil
	}
	return sql.EQ(column, status), true, nil
}

// categoryFilterEntry is one category comparison extracted from the filter.
type categoryFilterEntry struct {
	slug    string
	negated bool
}

// extractCategoryFilter collects category comparisons the way
// validateStatusFilter does for status: client errors are raised before any
// query is built, so a bad filter maps to INVALID_ARGUMENT instead of a
// flattened ent 500. Supported forms: `category:"x"` (and `category!= "x"`);
// any other operator or a non-string literal is rejected.
func extractCategoryFilter(filter filtering.Filter) ([]categoryFilterEntry, error) {
	if filter.CheckedExpr == nil || filter.CheckedExpr.Expr == nil {
		return nil, nil
	}
	var (
		out     []categoryFilterEntry
		invalid error
	)
	filtering.Walk(func(curr, _ *expr.Expr) bool {
		if invalid != nil {
			return false
		}
		call, ok := curr.GetExprKind().(*expr.Expr_CallExpr)
		if !ok {
			return true
		}
		function := call.CallExpr.GetFunction()
		args := call.CallExpr.GetArgs()
		for i, arg := range args {
			ident, ok := arg.GetExprKind().(*expr.Expr_IdentExpr)
			if !ok || ident.IdentExpr.GetName() != "category" {
				continue
			}
			value, ok := args[len(args)-1-i].GetExprKind().(*expr.Expr_ConstExpr)
			if !ok {
				invalid = fmt.Errorf("%w: category filter expects a slug string literal", biz.ErrArticleInvalidArgument)
				return false
			}
			entry := categoryFilterEntry{slug: value.ConstExpr.GetStringValue(), negated: function == filtering.FunctionNotEquals}
			if !entry.negated && function != filtering.FunctionHas && function != filtering.FunctionEquals {
				invalid = fmt.Errorf("%w: operator %q is not supported for category", biz.ErrArticleInvalidArgument, function)
				return false
			}
			out = append(out, entry)
			return true
		}
		return true
	}, filter.CheckedExpr.Expr)
	if invalid != nil {
		return nil, invalid
	}
	return out, nil
}

// categoryFilterPredicate translates one category comparison against the
// pre-resolved slug→id map. Missing slugs resolve to the zero UUID, which no
// row carries, so equality matches nothing while its negation matches
// everything — including uncategorized articles.
func categoryFilterPredicate(sel *sql.Selector, c ents.Comparison, ids map[string]uuid.UUID) (*sql.Predicate, bool, error) {
	slug, ok := c.Value.(string)
	if !ok {
		return nil, true, fmt.Errorf("category filter expects a slug string, got %T", c.Value)
	}
	id := ids[slug]
	column := sel.C(article.CategoryColumn)
	switch c.Function {
	case filtering.FunctionHas, filtering.FunctionEquals:
		if id == uuid.Nil {
			return sql.False(), true, nil
		}
		return sql.EQ(column, id), true, nil
	case filtering.FunctionNotEquals:
		if id == uuid.Nil {
			return nil, true, nil
		}
		// Uncategorized articles (NULL category) also match "not this
		// category".
		return sql.Or(sql.NEQ(column, id), sql.IsNull(column)), true, nil
	default:
		return nil, true, fmt.Errorf("operator %q is not supported for category", c.Function)
	}
}

// validateTagFilter rejects unsupported edge comparisons before ent flattens
// errors, preserving the client's INVALID_ARGUMENT response.
func validateTagFilter(filter filtering.Filter) error {
	if filter.CheckedExpr == nil || filter.CheckedExpr.Expr == nil {
		return nil
	}
	var invalid error
	filtering.Walk(func(curr, _ *expr.Expr) bool {
		if invalid != nil {
			return false
		}
		call := curr.GetCallExpr()
		if call == nil {
			return true
		}
		args := call.GetArgs()
		for i, arg := range args {
			if arg.GetIdentExpr().GetName() != "tag" {
				continue
			}
			switch call.GetFunction() {
			case filtering.FunctionHas, filtering.FunctionEquals, filtering.FunctionNotEquals:
			default:
				invalid = fmt.Errorf("%w: operator %q is not supported for tag", biz.ErrArticleInvalidArgument, call.GetFunction())
				return false
			}
			value := args[len(args)-1-i].GetConstExpr()
			if value == nil {
				invalid = fmt.Errorf("%w: tag filter expects a name string literal", biz.ErrArticleInvalidArgument)
				return false
			}
		}
		return true
	}, filter.CheckedExpr.Expr)
	return invalid
}

// tagFilterPredicate matches exact tag names through the existing many-to-many
// edge. Values remain bound parameters, including quotes and backslashes. A
// subquery avoids duplicate article rows when several tag branches match.
func tagFilterPredicate(sel *sql.Selector, c ents.Comparison) (*sql.Predicate, bool, error) {
	name, ok := c.Value.(string)
	if !ok {
		return nil, true, fmt.Errorf("tag filter expects a name string, got %T", c.Value)
	}
	edges := sql.Table(article.TagsTable)
	tags := sql.Table(tag.Table)
	matches := sql.Select(edges.C(article.TagsPrimaryKey[0])).From(edges).
		Join(tags).On(edges.C(article.TagsPrimaryKey[1]), tags.C(tag.FieldID)).
		Where(sql.EQ(tags.C(tag.FieldName), name))
	predicate := sql.In(sel.C(article.FieldID), matches)
	switch c.Function {
	case filtering.FunctionHas, filtering.FunctionEquals:
		return predicate, true, nil
	case filtering.FunctionNotEquals:
		return sql.Not(predicate), true, nil
	default:
		return nil, true, fmt.Errorf("operator %q is not supported for tag", c.Function)
	}
}
