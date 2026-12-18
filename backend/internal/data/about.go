package data

import (
	"context"

	"entgo.io/ent/dialect"
	"entgo.io/ent/dialect/sql"

	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/about"
)

const aboutSingletonKey = "main"

type aboutRepo struct{ data *Data }

func NewAboutRepo(data *Data) biz.AboutRepo { return &aboutRepo{data: data} }

func toBizAbout(po *ent.About) *biz.About {
	if po == nil {
		return nil
	}
	return &biz.About{
		ETag: editorETag(po.ID, po.Name, po.Headline, po.Intro, po.ProfileImage, po.CurrentFocus, po.Skills, po.Timeline, po.Contacts, po.RepresentativeLinks),
		ID:   po.ID, Name: po.Name, Headline: po.Headline, Intro: po.Intro, ProfileImage: po.ProfileImage,
		CurrentFocus: po.CurrentFocus, Skills: append([]biz.AboutSkillGroup(nil), po.Skills...),
		Timeline: append([]biz.AboutTimelineEntry(nil), po.Timeline...), Contacts: append([]biz.AboutContact(nil), po.Contacts...),
		RepresentativeLinks: append([]biz.AboutLink(nil), po.RepresentativeLinks...), UpdatedAt: po.UpdatedAt,
	}
}

func (r *aboutRepo) GetAbout(ctx context.Context) (*biz.About, error) {
	po, err := r.data.db.About.Query().Where(about.SingletonKeyEQ(aboutSingletonKey)).Only(ctx)
	if err != nil {
		if ent.IsNotFound(err) {
			return nil, biz.ErrAboutNotFound
		}
		return nil, err
	}
	return toBizAbout(po), nil
}

func (r *aboutRepo) UpdateAbout(ctx context.Context, a *biz.About) (*biz.About, error) {
	tx, err := r.data.db.Tx(ctx)
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()
	current, err := tx.About.Query().Where(about.SingletonKeyEQ(aboutSingletonKey), func(s *sql.Selector) {
		if s.Dialect() == dialect.MySQL {
			s.ForUpdate()
		}
	}).Only(ctx)
	if ent.IsNotFound(err) {
		if a.ETag != "" {
			return nil, errEditorConflict
		}
		po, createErr := tx.About.Create().SetSingletonKey(aboutSingletonKey).
			SetName(a.Name).SetHeadline(a.Headline).SetIntro(a.Intro).SetProfileImage(a.ProfileImage).
			SetCurrentFocus(a.CurrentFocus).SetSkills(a.Skills).SetTimeline(a.Timeline).SetContacts(a.Contacts).
			SetRepresentativeLinks(a.RepresentativeLinks).Save(ctx)
		if createErr != nil {
			return nil, createErr
		}
		return toBizAbout(po), tx.Commit()
	}
	if err != nil {
		return nil, err
	}
	if a.ETag != toBizAbout(current).ETag {
		return nil, errEditorConflict
	}
	// Recheck under the write lock, so a stale public read cannot erase private entries.
	if a.LegacyContacts {
		for _, c := range current.Contacts {
			if c.Hidden || c.QRCode != "" {
				return nil, biz.ErrAboutInvalidArgument
			}
		}
	}
	po, err := tx.About.UpdateOneID(current.ID).
		SetName(a.Name).SetHeadline(a.Headline).SetIntro(a.Intro).SetProfileImage(a.ProfileImage).
		SetCurrentFocus(a.CurrentFocus).SetSkills(a.Skills).SetTimeline(a.Timeline).SetContacts(a.Contacts).
		SetRepresentativeLinks(a.RepresentativeLinks).Save(ctx)
	if err != nil {
		return nil, err
	}
	return toBizAbout(po), tx.Commit()
}
