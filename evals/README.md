# References for Drawing Analyst

`<drawing name>.json`: dimensions read by a human. After reading the drawing, the program compares the
agent's answer with them; the agent itself does not see the reference. References repeat the dimensions
of the drawings, so they are not tracked by git. Format:

```json
{
  "dimensions": [
    {"name": "length", "kind": "length", "nominal": 200},
    {"name": "D12 holes", "kind": "diameter", "nominal": 12, "upper": 0.018, "quantity": 2}
  ]
}
```
