labs = []
categories = []
custom_fields_list = []

component_categories = []
component_custom_fields = []
component_actions = []  # extendable runtime-only UI list (non-persistent helpers permitted)
def get_color(index):
    colors = ["#FF9999", "#99CCFF", "#99FF99", "#FFCC99", "#FF99FF", "#FFFF99"]
    return colors[index % len(colors)]
