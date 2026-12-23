import { openArticle } from "../../lib/view";
Component({
  properties: { article: Object, reportId: String },
  methods: { open: openArticle },
});
