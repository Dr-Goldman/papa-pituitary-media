`feed.json` lists the pieces shown in the website gallery, in display order.

A piece may be added once Dr Goldman has approved its post. Until the post is live on
Instagram, `postedAt` and `instagramUrl` are null; fill them in when the link is confirmed.
Never list drafts that are still in review.
Leave out any image without website rights (for example figures from all-rights-reserved papers).
Image links are pinned to a commit, so later changes to `queue/` cannot break them.
The Mac mini scheduler reads only `queue/` and ignores this folder.
