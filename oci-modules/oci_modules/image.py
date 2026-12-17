"""Record the platform image chosen at launch in Pulumi state."""

import pulumi
from pulumi import dynamic


class _ImageSelectionProvider(dynamic.ResourceProvider):
    # The provider only keeps state. OCI calls run through the OCI provider.
    serialize_as_secret_always = False

    def check(self, olds, news):
        if olds.get("selector") == news.get("selector") and olds.get("image_id"):
            return dynamic.CheckResult({**news, "image_id": olds["image_id"]}, [])
        if not news.get("image_id"):
            return dynamic.CheckResult(news, [dynamic.CheckFailure("image_id", news["missing_image_error"])])
        return dynamic.CheckResult(news, [])

    def diff(self, _id, olds, news):
        return dynamic.DiffResult(changes=olds["image_id"] != news["image_id"] or olds["selector"] != news["selector"])

    def create(self, props):
        return dynamic.CreateResult(id_=props["image_id"], outs=props)

    def update(self, _id, _olds, news):
        return dynamic.UpdateResult(outs=news)


class ImageSelection(dynamic.Resource):
    image_id: pulumi.Output[str]

    def __init__(self, name, selector, image_id, missing_image_error, opts):
        super().__init__(_ImageSelectionProvider(), name, {
            "selector": selector, "image_id": image_id, "missing_image_error": missing_image_error,
        }, opts)
