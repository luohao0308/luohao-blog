package schema

import (
	"entgo.io/ent"
	"entgo.io/ent/schema/field"
	"entgo.io/ent/schema/index"
)

type Moment struct{ ent.Schema }

func (Moment) Mixin() []ent.Mixin { return []ent.Mixin{IDMixin{}, TimeMixin{}} }
func (Moment) Fields() []ent.Field {
	return []ent.Field{
		field.Text("content").NotEmpty(),
		field.JSON("images", []string{}),
		field.String("link_url").Default("").MaxLen(512),
		field.String("article_slug").Default("").MaxLen(64),
		field.String("project_slug").Default("").MaxLen(64),
		field.Bool("published").Default(false),
		field.Time("published_at").Optional().Nillable(),
	}
}
func (Moment) Indexes() []ent.Index {
	return []ent.Index{index.Fields("published", "published_at", "id"), index.Fields("project_slug", "published", "published_at", "id")}
}
