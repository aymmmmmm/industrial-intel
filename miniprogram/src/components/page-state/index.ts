import { login } from "../../lib/view";
Component({
  properties: {
    loading: Boolean,
    hasContent: Boolean,
    error: String,
    authRequired: Boolean,
  },
  methods: {
    login,
    retry() {
      this.triggerEvent("retry");
    },
  },
});
